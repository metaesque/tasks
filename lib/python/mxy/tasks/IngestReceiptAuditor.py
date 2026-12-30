"""Four-bucket ingest receipt accounting, audit logs, and pending guard."""

import hashlib
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .QuarantineBatchLedger import QuarantineBatchLedger
from .WorkspacePaths import WorkspacePaths


class IngestReceiptAuditor:
    """Computes 4-bucket ingest receipts, audit logs, and pending-quarantine guards."""

    MEM_LEDGER_RELS = (
        "qs/data/memory/memories.jsonl",
        "qs/data/memory/MEMORY.md",
        "qs/data/memory/STORIES_INDEX.md",
    )
    STRUCTURED_CHANNELS = ("MEM", "TODO", "REM", "ADD", "SPRINT_UPDATE", "RFQ")
    _TAG_PATH_RE = re.compile(
        r"^\s*\[(FILE|PATCH|APPEND):([^\]\s]+)(?:\s+[^\]]+)?\]\s*$",
        re.IGNORECASE,
    )

    @classmethod
    def _statFile(cls, abs_path: Path) -> Dict[str, Any]:
        """Return LF-normalized SHA-256 and physical line count for abs_path."""
        if not abs_path.is_file():
            return {"sha256": None, "lines": 0}
        try:
            raw = abs_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {"sha256": None, "lines": 0}
        norm = raw.replace("\r\n", "\n").replace("\r", "\n")
        sha = hashlib.sha256(norm.encode("utf-8")).hexdigest()
        n_lines = len(norm.splitlines()) if norm else 0
        return {"sha256": sha, "lines": n_lines}

    @classmethod
    def _formatSha8(cls, sha_val: Optional[str]) -> str:
        """Return 8-hex digest prefix or literal none when file was absent."""
        clean = str(sha_val or "").strip().lower()
        return clean[:8] if clean else "none"

    @classmethod
    def _formatDelta(cls, delta: int) -> str:
        """Format signed integer line delta string for single-line audit logs."""
        if delta > 0:
            return f"+{delta}"
        return str(int(delta))

    @classmethod
    def _emitLine(
        cls, line: str, emit_fn: Optional[Callable[[str], None]] = None
    ) -> str:
        """Emit one audit log line via emit_fn or stdout and return the line."""
        if callable(emit_fn):
            emit_fn(line)
        else:
            print(line, flush=True)
        return line

    @classmethod
    def _extractDirectChannels(
        cls,
        paths: WorkspacePaths,
        direct_blocks: Optional[Mapping[str, Any]] = None,
        raw_text: Optional[str] = None,
    ) -> Dict[str, str]:
        """Map workspace-relative paths to FILE, PATCH, or APPEND channel tags."""
        ch_map: Dict[str, str] = {}
        if isinstance(direct_blocks, Mapping):
            for op_key in ("FILE", "FILE_PART", "PATCH", "APPEND"):
                canon = "FILE" if op_key == "FILE_PART" else op_key
                for entry in direct_blocks.get(op_key) or ():
                    if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                        rel = (
                            paths.format_rel(entry[1])
                            if isinstance(entry[1], Path)
                            else str(entry[0] or "").strip()
                        )
                        if rel:
                            ch_map[rel] = canon
        if raw_text:
            for ln in str(raw_text).replace("\r\n", "\n").splitlines():
                m = cls._TAG_PATH_RE.match(ln)
                if not m:
                    continue
                op_name = m.group(1).upper()
                tp, err = paths.resolve_safe_file_target(m.group(2).strip())
                if err is None and tp is not None:
                    ch_map[paths.format_rel(tp)] = op_name
        return ch_map

    @classmethod
    def parseMergeOptions(
        cls, body: Mapping[str, Any]
    ) -> Tuple[Optional[bool], Optional[str]]:
        """Parse tri-state merge_quarantine (True/False/None) and quarantine_id."""
        raw_mq = None
        if "merge_quarantine" in body:
            raw_mq = body.get("merge_quarantine")
        elif "mergeQuarantine" in body:
            raw_mq = body.get("mergeQuarantine")
        merge_opt: Optional[bool] = None
        if raw_mq is not None:
            if isinstance(raw_mq, bool):
                merge_opt = raw_mq
            elif isinstance(raw_mq, str):
                low = raw_mq.strip().lower()
                if low in ("true", "1", "yes"):
                    merge_opt = True
                elif low in ("false", "0", "no"):
                    merge_opt = False
            else:
                merge_opt = bool(raw_mq)
        raw_qid = body.get("quarantine_id") or body.get("quarantineId")
        qid = str(raw_qid).strip() if raw_qid not in (None, "") else None
        return merge_opt, qid

    @classmethod
    def snapshotPreState(
        cls,
        paths: WorkspacePaths,
        blocks: Optional[Mapping[str, Any]] = None,
        targets: Optional[Mapping[str, Path]] = None,
        quarantine_dir: Optional[Path] = None,
        raw_text: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Capture pre-write SHA-256 and line counts for candidate target paths."""
        base_paths = paths.with_scope(None)
        rels: List[str] = []
        seen: set[str] = set()

        def _add_rel(rel: str) -> None:
            clean = str(rel or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                rels.append(clean)

        if isinstance(blocks, Mapping):
            for key in ("FILE", "FILE_PART", "PATCH", "APPEND", "RESOLVED_PATCH_FILES"):
                for entry in blocks.get(key) or ():
                    if isinstance(entry, (tuple, list)) and len(entry) >= 2 and isinstance(entry[1], Path):
                        _add_rel(base_paths.format_rel(entry[1]))
        for rel in cls._extractDirectChannels(base_paths, None, raw_text).keys():
            _add_rel(rel)
        if quarantine_dir is not None:
            q_files = quarantine_dir / "files"
            if q_files.is_dir():
                for q_f in sorted(q_files.rglob("*")):
                    if q_f.is_file():
                        rel_q = str(q_f.relative_to(q_files)).replace("\\", "/")
                        _add_rel(rel_q)
        if isinstance(targets, Mapping):
            for tp in targets.values():
                if isinstance(tp, Path):
                    _add_rel(base_paths.format_rel(tp))
        for mem_rel in cls.MEM_LEDGER_RELS:
            _add_rel(mem_rel)

        snap: Dict[str, Dict[str, Any]] = {}
        for rel in rels:
            tp, err = base_paths.resolve_safe_file_target(rel)
            if err is None and tp is not None:
                snap[rel] = cls._statFile(tp)
        return snap

    @classmethod
    def buildPendingStatus(
        cls,
        paths: WorkspacePaths,
        *,
        scope_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return compact active pending_quarantine metadata for status or guards."""
        pending = QuarantineBatchLedger.findPendingBatch(
            paths,
            scope_id=scope_id,
            chat_scope=chat_scope,
            session_id=session_id,
            tab_id=tab_id,
        )
        if pending is None:
            return None
        return {
            "quarantine_id": pending["quarantine_id"],
            "status": pending["status"],
            "scope_id": pending.get("scope_id"),
            "chat_id": pending.get("chat_id") or "",
            "turn_index": int(pending.get("turn_index") or 0),
            "staged_files": list(pending.get("staged_files") or []),
            "broken_files": list(pending.get("broken_files") or []),
            "staged_count": len(pending.get("staged_files") or []),
            "file_count": int(pending.get("file_count") or 0),
            "error_count": int(pending.get("error_count") or 0),
            "files_dir": pending.get("files_dir") or "",
            "errors_path": pending.get("errors_path") or "",
        }

    @classmethod
    def evaluatePendingGuard(
        cls,
        paths: WorkspacePaths,
        *,
        merge_quarantine: Optional[bool] = None,
        quarantine_id: Optional[str] = None,
        scope_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Evaluate tri-state merge_quarantine guard against active pending shards."""
        qid = str(quarantine_id or "").strip() or None
        if merge_quarantine is True or (merge_quarantine is None and qid is not None):
            rec, err = QuarantineBatchLedger.validateMergeTarget(
                paths,
                quarantine_id=qid,
                scope_id=scope_id,
                chat_scope=chat_scope,
                session_id=session_id,
                tab_id=tab_id,
            )
            if err is not None:
                return {
                    "mode": "reject_stale",
                    "should_merge": False,
                    "error": err,
                    "status_code": 409,
                    "pending_quarantine": None,
                    "warning": None,
                    "bound_batch": rec,
                }
            if rec is not None:
                return {
                    "mode": "merge",
                    "should_merge": True,
                    "error": None,
                    "target_scope": rec.get("scope_id") or scope_id,
                    "quarantine_id": rec.get("quarantine_id"),
                    "pending_quarantine": None,
                    "warning": None,
                    "bound_batch": rec,
                }
            return {
                "mode": "direct",
                "should_merge": False,
                "error": None,
                "target_scope": scope_id,
                "quarantine_id": None,
                "pending_quarantine": None,
                "warning": None,
                "bound_batch": None,
            }

        pending = cls.buildPendingStatus(
            paths,
            scope_id=scope_id,
            chat_scope=chat_scope,
            session_id=session_id,
            tab_id=tab_id,
        )
        if pending is None or not pending.get("staged_files"):
            return {
                "mode": "delta_only" if merge_quarantine is False else "direct",
                "should_merge": False,
                "error": None,
                "pending_quarantine": pending,
                "warning": None,
                "bound_batch": None,
            }
        n_staged = len(pending["staged_files"])
        if merge_quarantine is False:
            return {
                "mode": "delta_only",
                "should_merge": False,
                "error": None,
                "pending_quarantine": pending,
                "warning": None,
                "bound_batch": None,
            }
        warn_msg = (
            f"Pending quarantine {pending['quarantine_id']} still holds "
            f"{n_staged} staged file(s); pass merge_quarantine=true to promote "
            "or merge_quarantine=false for delta-only apply."
        )
        return {
            "mode": "warn_pending",
            "should_merge": False,
            "error": None,
            "pending_quarantine": pending,
            "warning": warn_msg,
            "bound_batch": None,
        }

    @classmethod
    def _resolveStructuredSummary(
        cls,
        paths: WorkspacePaths,
        counts: Mapping[str, Any],
        written_rels: Sequence[str],
        targets: Optional[Mapping[str, Path]] = None,
        sprint_updates: Optional[Sequence[Any]] = None,
    ) -> Tuple[Dict[str, Any], set[str], Dict[str, str]]:
        """Compute structured record counts, target ledger paths, and primary map."""
        base_paths = paths.with_scope(None)
        rec_counts: Dict[str, int] = {}
        for ch in ("MEM", "TODO", "REM", "ADD"):
            val = int(counts.get(ch) or 0)
            if val > 0:
                rec_counts[ch] = val
        su_val = max(int(counts.get("SPRINT_UPDATE") or 0), len(sprint_updates or ()))
        if su_val > 0:
            rec_counts["SPRINT_UPDATE"] = su_val
        rfq_val = max(int(counts.get("RFQ") or 0), int(counts.get("JSON") or 0))
        if rfq_val > 0:
            rec_counts["RFQ"] = rfq_val

        written_set = {str(r) for r in written_rels}
        ledger_paths: List[str] = []
        primary_rel: Dict[str, str] = {}
        if rec_counts.get("MEM", 0) > 0:
            for m_rel in cls.MEM_LEDGER_RELS:
                if m_rel in written_set or (base_paths.projects_root / m_rel).is_file():
                    if m_rel not in ledger_paths:
                        ledger_paths.append(m_rel)
            primary_rel["MEM"] = cls.MEM_LEDGER_RELS[0]
        t_map = targets if isinstance(targets, Mapping) else {}
        for ch, t_key in (("TODO", "TODO"), ("REM", "REM"), ("ADD", "ADD"), ("RFQ", "JSON")):
            if rec_counts.get(ch, 0) <= 0:
                continue
            tp = t_map.get(t_key)
            if isinstance(tp, Path):
                rel = base_paths.format_rel(tp)
                primary_rel[ch] = rel
                if rel not in ledger_paths:
                    ledger_paths.append(rel)
        if rec_counts.get("SPRINT_UPDATE", 0) > 0:
            primary_rel["SPRINT_UPDATE"] = "tasks/data/active_sprint.json"

        summary = {
            "total": sum(rec_counts.values()),
            "counts": rec_counts,
            "ledger_paths": ledger_paths,
        }
        return summary, set(ledger_paths), primary_rel

    @classmethod
    def buildReceipts(
        cls,
        paths: WorkspacePaths,
        *,
        pre_state: Mapping[str, Mapping[str, Any]],
        counts: Mapping[str, Any],
        written_rels: Sequence[str],
        direct_blocks: Optional[Mapping[str, Any]] = None,
        raw_text: Optional[str] = None,
        promoted_from_quarantine: bool = False,
        quarantine_id: Optional[str] = None,
        targets: Optional[Mapping[str, Path]] = None,
        sprint_updates: Optional[Sequence[Any]] = None,
    ) -> Dict[str, Any]:
        """Compute disjoint 4-bucket ingest receipts and per-artifact op_receipts."""
        base_paths = paths.with_scope(None)
        direct_map = cls._extractDirectChannels(base_paths, direct_blocks, raw_text)
        structured, ledger_set, primary_rel = cls._resolveStructuredSummary(
            base_paths, counts, written_rels, targets=targets, sprint_updates=sprint_updates
        )
        direct_written: List[str] = []
        promoted_written: List[str] = []
        noop_files: List[str] = []
        op_receipts: List[Dict[str, Any]] = []

        ordered_rels: List[str] = []
        seen_rels: set[str] = set()
        for rel in list(written_rels) + list(direct_map.keys()):
            clean = str(rel or "").strip()
            if clean and clean not in seen_rels:
                seen_rels.add(clean)
                ordered_rels.append(clean)

        for rel in ordered_rels:
            if rel in ledger_set and rel not in direct_map:
                continue
            tp, err = base_paths.resolve_safe_file_target(rel)
            if err is not None or tp is None:
                continue
            pre = pre_state.get(rel) or {"sha256": None, "lines": 0}
            post = cls._statFile(tp)
            pre_sha = pre.get("sha256")
            post_sha = post.get("sha256")
            delta = int(post.get("lines") or 0) - int(pre.get("lines") or 0)

            if post_sha is None:
                continue
            if pre_sha is not None and pre_sha == post_sha:
                noop_files.append(rel)
                op_receipts.append({
                    "op": "NOOP",
                    "rel_path": rel,
                    "pre_sha8": cls._formatSha8(pre_sha),
                    "post_sha8": cls._formatSha8(post_sha),
                    "line_delta": 0,
                    "bucket": "noop",
                })
                continue

            if rel in direct_map:
                op_tag = direct_map[rel]
                direct_written.append(rel)
                bucket = "direct"
            elif promoted_from_quarantine:
                op_tag = "OVERLAY_PROMOTE"
                promoted_written.append(rel)
                bucket = "quarantine"
            else:
                op_tag = "FILE"
                direct_written.append(rel)
                bucket = "direct"

            op_receipts.append({
                "op": op_tag,
                "rel_path": rel,
                "pre_sha8": cls._formatSha8(pre_sha),
                "post_sha8": cls._formatSha8(post_sha),
                "line_delta": delta,
                "bucket": bucket,
            })

        for ch, cnt in structured["counts"].items():
            rel = primary_rel.get(ch) or ch.lower()
            pre = pre_state.get(rel) or {"sha256": None, "lines": 0}
            tp, err = base_paths.resolve_safe_file_target(rel)
            post = cls._statFile(tp) if (err is None and tp is not None) else {"sha256": None, "lines": 0}
            delta = int(post.get("lines") or 0) - int(pre.get("lines") or 0)
            op_receipts.append({
                "op": ch,
                "rel_path": rel,
                "pre_sha8": cls._formatSha8(pre.get("sha256")),
                "post_sha8": cls._formatSha8(post.get("sha256")),
                "line_delta": delta,
                "count": int(cnt),
                "bucket": "structured",
            })

        total_mutations = (
            len(direct_written) + len(promoted_written) + int(structured["total"])
        )
        return {
            "direct_files_written": direct_written,
            "quarantine_files_promoted": promoted_written,
            "source_quarantine_id": quarantine_id if promoted_written else None,
            "structured_records_applied": structured,
            "noop_identical_files": noop_files,
            "total_mutations": total_mutations,
            "op_receipts": op_receipts,
        }

    @classmethod
    def emitStartLog(
        cls,
        *,
        request_id: Any,
        chat_scope: Optional[str] = None,
        chat_id: Optional[str] = None,
        turn: Optional[Any] = None,
        merge_quarantine: Optional[bool] = None,
        quarantine_id: Optional[str] = None,
        emit_fn: Optional[Callable[[str], None]] = None,
    ) -> str:
        """Emit single-line INGEST_START bridge audit log."""
        eff_chat = (
            QuarantineBatchLedger.extractChatId(chat_id)
            or QuarantineBatchLedger.extractChatId(chat_scope)
            or "none"
        )
        mq_lbl = "omitted" if merge_quarantine is None else str(bool(merge_quarantine)).lower()
        qid_lbl = str(quarantine_id or "none").strip() or "none"
        turn_lbl = QuarantineBatchLedger.normalizeTurnIndex(turn)
        line = (
            f"INGEST_START request_id={request_id} chat_id={eff_chat} "
            f"turn={turn_lbl} merge_quarantine={mq_lbl} quarantine_id={qid_lbl}"
        )
        return cls._emitLine(line, emit_fn=emit_fn)

    @classmethod
    def emitCommitLogs(
        cls,
        *,
        request_id: Any,
        receipts: Mapping[str, Any],
        quarantine_id: Optional[str] = None,
        emit_fn: Optional[Callable[[str], None]] = None,
    ) -> List[str]:
        """Emit one INGEST_OP per artifact and a closing INGEST_COMMIT summary."""
        lines: List[str] = []
        for item in receipts.get("op_receipts") or ():
            if not isinstance(item, Mapping):
                continue
            op_line = (
                f"INGEST_OP op={item.get('op')} rel_path={item.get('rel_path')} "
                f"pre_sha8={item.get('pre_sha8', 'none')} "
                f"post_sha8={item.get('post_sha8', 'none')} "
                f"line_delta={cls._formatDelta(int(item.get('line_delta') or 0))}"
            )
            lines.append(cls._emitLine(op_line, emit_fn=emit_fn))
        direct_n = len(receipts.get("direct_files_written") or ())
        prom_n = len(receipts.get("quarantine_files_promoted") or ())
        rec_obj = receipts.get("structured_records_applied") or {}
        rec_n = int(rec_obj.get("total") or 0) if isinstance(rec_obj, Mapping) else 0
        noop_n = len(receipts.get("noop_identical_files") or ())
        tot_n = int(receipts.get("total_mutations") or 0)
        qid_lbl = str(quarantine_id or receipts.get("source_quarantine_id") or "none").strip() or "none"
        commit_line = (
            f"INGEST_COMMIT request_id={request_id} total_mutations={tot_n} "
            f"direct={direct_n} promoted={prom_n} records={rec_n} "
            f"noop={noop_n} quarantine_id={qid_lbl}"
        )
        lines.append(cls._emitLine(commit_line, emit_fn=emit_fn))
        return lines

    @classmethod
    def emitQuarantineLog(
        cls,
        *,
        request_id: Any,
        quarantine_info: Mapping[str, Any],
        chat_scope: Optional[str] = None,
        chat_id: Optional[str] = None,
        turn: Optional[Any] = None,
        emit_fn: Optional[Callable[[str], None]] = None,
    ) -> str:
        """Emit single-line INGEST_QUARANTINE summary log on validation failure."""
        eff_chat = (
            QuarantineBatchLedger.extractChatId(chat_id)
            or QuarantineBatchLedger.extractChatId(chat_scope)
            or "none"
        )
        qid_lbl = str(quarantine_info.get("quarantine_id") or "none").strip() or "none"
        staged = quarantine_info.get("staged_files") or quarantine_info.get("staged_quarantine_files") or ()
        errs = quarantine_info.get("errors") or ()
        err_n = int(quarantine_info.get("error_count") if quarantine_info.get("error_count") is not None else len(errs))
        turn_lbl = QuarantineBatchLedger.normalizeTurnIndex(
            turn if turn is not None else quarantine_info.get("turn_index")
        )
        line = (
            f"INGEST_QUARANTINE request_id={request_id} quarantine_id={qid_lbl} "
            f"staged={len(staged)} errors={err_n} chat_id={eff_chat} turn={turn_lbl}"
        )
        return cls._emitLine(line, emit_fn=emit_fn)

    @classmethod
    def attachReceiptsAndAudit(
        cls,
        paths: WorkspacePaths,
        payload: Dict[str, Any],
        *,
        request_id: Any,
        pre_state: Mapping[str, Mapping[str, Any]],
        counts: Mapping[str, Any],
        written_rels: Sequence[str],
        direct_blocks: Optional[Mapping[str, Any]] = None,
        raw_text: Optional[str] = None,
        promoted_from_quarantine: bool = False,
        quarantine_id: Optional[str] = None,
        targets: Optional[Mapping[str, Path]] = None,
        sprint_updates: Optional[Sequence[Any]] = None,
        pending_guard: Optional[Mapping[str, Any]] = None,
        emit_fn: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Attach 4-bucket receipts, pending warnings, and emit INGEST_OP/COMMIT logs."""
        receipts = cls.buildReceipts(
            paths,
            pre_state=pre_state,
            counts=counts,
            written_rels=written_rels,
            direct_blocks=direct_blocks,
            raw_text=raw_text,
            promoted_from_quarantine=promoted_from_quarantine,
            quarantine_id=quarantine_id,
            targets=targets,
            sprint_updates=sprint_updates,
        )
        payload.update(receipts)
        if quarantine_id:
            payload["quarantine_id"] = quarantine_id
        if isinstance(pending_guard, Mapping):
            pq = pending_guard.get("pending_quarantine")
            if pq is not None:
                payload["pending_quarantine"] = pq
            warn = pending_guard.get("warning")
            if warn:
                payload["pending_quarantine_warning"] = warn
            if pending_guard.get("mode"):
                payload["merge_quarantine_mode"] = pending_guard["mode"]
        cls.emitCommitLogs(
            request_id=request_id,
            receipts=receipts,
            quarantine_id=quarantine_id,
            emit_fn=emit_fn,
        )
        return payload

    @classmethod
    def enrichQuarantineResponse(
        cls,
        resp: Dict[str, Any],
        quarantine_info: Mapping[str, Any],
        *,
        request_id: Any,
        chat_scope: Optional[str] = None,
        turn: Optional[Any] = None,
        emit_fn: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Stamp quarantine_id + staged_files onto failure response and log."""
        qid = str(quarantine_info.get("quarantine_id") or "").strip() or None
        staged = list(
            quarantine_info.get("staged_files")
            or quarantine_info.get("staged_quarantine_files")
            or ()
        )
        if qid:
            resp["quarantine_id"] = qid
            if isinstance(resp.get("quarantine"), dict):
                resp["quarantine"]["quarantine_id"] = qid
        resp["staged_files"] = staged
        if isinstance(resp.get("quarantine"), dict):
            resp["quarantine"]["staged_files"] = staged
        cls.emitQuarantineLog(
            request_id=request_id,
            quarantine_info=quarantine_info,
            chat_scope=chat_scope,
            turn=turn,
            emit_fn=emit_fn,
        )
        return resp
