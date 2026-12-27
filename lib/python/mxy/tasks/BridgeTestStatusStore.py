"""Sharded test-status lookup, seq-id stamping, & ack store for ChelaX bridge."""

import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # AtomicFileWriter  # noqa: E402
from .FileAttributionLedger import FileAttributionLedger  # noqa: E402
from .SprintStateLedger import SprintStateLedger  # noqa: E402
from .TracebackSliceExtractor import TracebackSliceExtractor  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402


class BridgeTestStatusStore:
    """Manages sharded test-run status reads, seq stamps, and acknowledgements."""

    CLI_SCOPE_TOKENS = frozenset({"global", "local", "cli", "cli:local", "cli_local"})

    @staticmethod
    def ensureTestSeqStamps(
        paths: WorkspacePaths,
        payload: Optional[Dict[str, Any]],
        allocate_if_missing: bool = False,
    ) -> Tuple[Optional[int], int]:
        """Resolve or allocate monotonic (test_run_id, ingest_seq) on test payloads."""
        attr = FileAttributionLedger(paths.with_scope(None))
        meta = (
            payload.get("meta")
            if isinstance(payload, dict) and isinstance(payload.get("meta"), dict)
            else None
        )
        raw_tid = (payload or {}).get("test_run_id") if isinstance(payload, dict) else None
        if raw_tid is None and isinstance(meta, dict):
            raw_tid = meta.get("test_run_id")
        raw_iseq = (payload or {}).get("ingest_seq") if isinstance(payload, dict) else None
        if raw_iseq is None and isinstance(meta, dict):
            raw_iseq = meta.get("ingest_seq")
        tid = (
            int(raw_tid)
            if isinstance(raw_tid, int) and not isinstance(raw_tid, bool) and raw_tid > 0
            else None
        )
        iseq = (
            int(raw_iseq)
            if isinstance(raw_iseq, int) and not isinstance(raw_iseq, bool) and raw_iseq >= 0
            else None
        )
        if tid is None and allocate_if_missing:
            tid, alloc_iseq = attr.next_test_run_id()
            iseq = alloc_iseq if iseq is None else iseq
        elif iseq is None:
            iseq = int(attr.load().get("ingest_seq") or 0)
        if isinstance(payload, dict):
            if tid is not None:
                payload["test_run_id"] = tid
            payload["ingest_seq"] = iseq
        if isinstance(meta, dict):
            if tid is not None and not meta.get("test_run_id"):
                meta["test_run_id"] = tid
            if meta.get("ingest_seq") is None:
                meta["ingest_seq"] = iseq
        return tid, iseq

    @classmethod
    def extractTracebackSlices(
        cls,
        paths: WorkspacePaths,
        ok_flag: bool,
        raw_output: str,
        bridge_cls: Any = None,
        log_sha12: Optional[str] = None,
        log_bytes: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Extract or return memoized failing symbol slices on test failure."""
        if ok_flag or not raw_output or not raw_output.strip():
            return []
        ext_fn = getattr(bridge_cls, "_extract_traceback_slices", None)
        if (
            callable(ext_fn)
            and getattr(ext_fn, "__qualname__", "") != "HodoBridgeHandler._extract_traceback_slices"
        ):
            try:
                return ext_fn(paths, ok_flag, raw_output, log_sha12=log_sha12, log_bytes=log_bytes)
            except TypeError:
                return ext_fn(paths, ok_flag, raw_output)
        return TracebackSliceExtractor(paths.with_scope(None)).extract_from_text(
            raw_output, log_sha12=log_sha12, log_bytes=log_bytes
        )

    @staticmethod
    def findMatchingTestShard(
        paths: WorkspacePaths,
        c_sess: str,
        c_tab: str,
        include_unscoped: bool = False,
    ) -> Optional[WorkspacePaths]:
        """Locate newest .test_runs shard matching session/tab (or latest overall)."""
        unscoped = paths.with_scope(None)
        cands: List[Tuple[Optional[str], Path]] = []
        if include_unscoped and unscoped.last_test_run_path.is_file():
            cands.append((None, unscoped.last_test_run_path))
        runs_dir = unscoped.todo_engine_data_dir / WorkspacePaths.TEST_RUNS_DIRNAME
        if runs_dir.is_dir():
            for d in runs_dir.iterdir():
                if d.is_dir() and (d / "last_test_run.json").is_file():
                    cands.append((d.name, d / "last_test_run.json"))
        best_key, best_paths = (-1.0, -1), None
        for scope_name, run_f in cands:
            try:
                meta = json.loads(run_f.read_text(encoding="utf-8"))
                st_ns = run_f.stat().st_mtime_ns
            except Exception:
                continue
            if not isinstance(meta, dict):
                continue
            if not include_unscoped:
                m_sess = str(meta.get("origin_session_id") or "").strip()
                m_tab = str(meta.get("origin_tab_id") or "").strip()
                sess_hit = bool(c_sess) and m_sess == c_sess
                tab_hit = bool(c_tab) and (m_tab == c_tab or m_sess == f"gemx:{c_tab}")
                if not (sess_hit or tab_hit):
                    continue
            cand_key = (float(meta.get("mtime") or 0.0), st_ns)
            if cand_key > best_key:
                best_key = cand_key
                best_paths = unscoped if scope_name is None else paths.with_scope(scope_name)
        return best_paths

    @classmethod
    def resolveIsolatedTestPaths(
        cls,
        paths: WorkspacePaths,
        chat_scope: Optional[str],
        session_id: Optional[str],
        tab_id: Optional[Any],
    ) -> Tuple[Optional[WorkspacePaths], bool, str, str]:
        """Resolve sharded WorkspacePaths for isolated callers without global fallback."""
        c_chat = str(chat_scope).strip() if chat_scope is not None else ""
        c_sess = str(session_id).strip() if session_id is not None else ""
        c_tab = str(tab_id).strip() if tab_id is not None and not isinstance(tab_id, bool) else ""
        has_chat = bool(c_chat) and c_chat.lower() not in cls.CLI_SCOPE_TOKENS
        has_sess = bool(c_sess) and c_sess.lower() not in cls.CLI_SCOPE_TOKENS
        has_tab = bool(c_tab) and c_tab.lower() not in cls.CLI_SCOPE_TOKENS
        if not (has_chat or has_sess or has_tab or bool(paths.scope_id)):
            unscoped = paths.with_scope(None)
            if not (c_chat or c_sess or c_tab):
                latest = cls.findMatchingTestShard(paths, "", "", include_unscoped=True)
                if latest is not None:
                    return latest, False, "", ""
            return unscoped, False, "", ""
        scope = (
            WorkspacePaths.sanitize_scope_id(c_chat) if has_chat
            else WorkspacePaths.sanitize_scope_id(c_sess) if has_sess
            else WorkspacePaths.resolve_test_scope_id(None, None, c_tab) if has_tab
            else paths.scope_id
        )
        eff_paths = paths.with_scope(scope) if scope else None
        if not has_chat and (has_sess or has_tab) and (
            eff_paths is None or not eff_paths.last_test_run_path.is_file()
        ):
            hit = cls.findMatchingTestShard(
                paths, c_sess if has_sess else "", c_tab if has_tab else ""
            )
            if hit is not None:
                eff_paths = hit
        return eff_paths, True, (c_chat if has_chat else ""), (c_sess if has_sess else "")

    @staticmethod
    def _isScopeMismatch(
        target_paths: WorkspacePaths, meta: Dict[str, Any], eff_chat: str, eff_sess: str
    ) -> bool:
        """Return True when meta provenance does not match isolated target_paths."""
        orig_c = str(meta.get("origin_chat_scope") or "").strip()
        orig_s = str(meta.get("origin_session_id") or "").strip()
        if eff_chat and orig_c and WorkspacePaths.sanitize_scope_id(orig_c) != target_paths.scope_id:
            return True
        return bool(
            target_paths.scope_id in ("app", "root_app") and eff_sess and orig_s and orig_s != eff_sess
        )

    @classmethod
    def readLastTestStatus(
        cls,
        paths: WorkspacePaths,
        include_output: bool = False,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Load sharded per-chat/session test status without unscoped fallback."""
        cur_iseq = int(FileAttributionLedger(paths.with_scope(None)).load().get("ingest_seq") or 0)
        target_paths, isolated, eff_chat, eff_sess = cls.resolveIsolatedTestPaths(
            paths, chat_scope, session_id, tab_id
        )
        if target_paths is None:
            empty: Dict[str, Any] = {
                "ok": True, "meta": None, "exists": False, "traceback_slices": [],
                "test_run_id": None, "ingest_seq": cur_iseq, "current_ingest_seq": cur_iseq,
                "rel_path": "tasks/data/.test_runs/unscoped/last_test_output.txt",
            }
            if include_output:
                empty["output"] = ""
            return empty

        run_path, out_path = target_paths.last_test_run_path, target_paths.last_test_output_path
        meta: Optional[Dict[str, Any]] = None
        if run_path.is_file():
            try:
                loaded = json.loads(run_path.read_text(encoding="utf-8"))
                meta = loaded if isinstance(loaded, dict) else None
            except Exception:
                meta = None
        if isolated and isinstance(meta, dict) and cls._isScopeMismatch(target_paths, meta, eff_chat, eff_sess):
            meta = None

        out_exists = out_path.is_file()
        has_run = (meta is not None) if isolated else out_exists
        raw_out, tb_slices = "", []
        if include_output and has_run and out_exists:
            raw_out = out_path.read_text(encoding="utf-8", errors="replace")
            if isinstance(meta, dict) and meta.get("ok") is False and raw_out:
                sha12, b_len = TracebackSliceExtractor.compute_log_memo_key(raw_out)
                tb_slices = cls.extractTracebackSlices(
                    paths, False, raw_out, bridge_cls=bridge_cls, log_sha12=sha12, log_bytes=b_len
                )
        tid = int(meta["test_run_id"]) if isinstance(meta, dict) and isinstance(meta.get("test_run_id"), int) else None
        iseq = int(meta["ingest_seq"]) if isinstance(meta, dict) and isinstance(meta.get("ingest_seq"), int) else cur_iseq
        payload: Dict[str, Any] = {
            "ok": True, "meta": meta, "rel_path": paths.format_rel(out_path),
            "exists": bool(has_run and out_exists), "traceback_slices": tb_slices,
            "test_run_id": tid, "ingest_seq": iseq, "current_ingest_seq": cur_iseq,
        }
        if include_output:
            payload["output"] = raw_out
        return payload

    @classmethod
    def executeAckTestRun(
        cls,
        paths: WorkspacePaths,
        mtime: Optional[Any] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        bridge_cls: Any = None,
        test_run_id: Optional[Any] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Mark target sharded (or explicit CLI) last_test_run.json acknowledged."""
        _ = bridge_cls
        cur_iseq = int(FileAttributionLedger(paths.with_scope(None)).load().get("ingest_seq") or 0)
        target_paths, isolated, eff_chat, eff_sess = cls.resolveIsolatedTestPaths(
            paths, chat_scope, session_id, tab_id
        )
        if target_paths is None or not target_paths.last_test_run_path.is_file():
            return 200, {"ok": True, "updated": False, "meta": None, "test_run_id": None, "ingest_seq": cur_iseq}
        run_p = target_paths.last_test_run_path
        try:
            meta = json.loads(run_p.read_text(encoding="utf-8"))
        except Exception as exc:
            return 500, {"ok": False, "error": f"Failed reading last_test_run.json: {exc}"}
        if not isinstance(meta, dict):
            return 200, {"ok": True, "updated": False, "meta": None, "test_run_id": None, "ingest_seq": cur_iseq}
        m_tid = meta.get("test_run_id")
        m_iseq = int(meta["ingest_seq"]) if isinstance(meta.get("ingest_seq"), int) else cur_iseq
        if isolated and cls._isScopeMismatch(target_paths, meta, eff_chat, eff_sess):
            return 200, {"ok": True, "updated": False, "meta": None, "test_run_id": None, "ingest_seq": cur_iseq}
        if test_run_id is not None and not isinstance(test_run_id, bool) and m_tid is not None:
            try:
                if int(m_tid) != int(test_run_id):
                    return 200, {"ok": True, "updated": False, "meta": meta, "test_run_id": m_tid, "ingest_seq": m_iseq}
            except (TypeError, ValueError):
                pass
        if mtime is not None and not isinstance(mtime, bool):
            try:
                cur_m = float(meta.get("mtime") or 0.0)
                if cur_m > 0.0 and abs(cur_m - float(mtime)) > 1.0:
                    return 200, {"ok": True, "updated": False, "meta": meta, "test_run_id": m_tid, "ingest_seq": m_iseq}
            except (TypeError, ValueError):
                pass
        meta["acknowledged"] = True
        meta["acknowledged_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        ack_by = SprintStateLedger.normalize_session_id(session_id, tab_id, default_session="")
        if ack_by:
            meta["acknowledged_by"] = ack_by
        workspace.AtomicFileWriter.write_json_atomic(run_p, meta, indent=2)
        return 200, {"ok": True, "updated": True, "meta": meta, "test_run_id": m_tid, "ingest_seq": m_iseq}
