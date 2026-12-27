"""Single-flight coalescing background worker for deferred Tier-2 chat refreshes."""

from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, Mapping, Optional, Tuple


class ArchiveRefreshQueue:
    """Coalesces heavy IntermediaryStore, HeaderCache, and digest rebuilds off HTTP."""

    WORKER_NAME: str = "wmc-archive-refresh"
    _LOCK = threading.Lock()
    _COND = threading.Condition(_LOCK)
    _PENDING: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    _INFLIGHT: Optional[Tuple[str, str, str]] = None
    _WORKER: Optional[threading.Thread] = None
    _REFRESH_FN: Optional[Callable[[Dict[str, Any]], None]] = None
    _SEQ: int = 0

    @classmethod
    def _makeKey(
        cls, projects_root: Path, account: str, chat_id: str
    ) -> Tuple[str, str, str]:
        """Build canonical (root_key, account, chat_id_lower) coalescing key."""
        return (
            str(Path(projects_root).resolve()),
            str(account or "").strip(),
            str(chat_id or "").strip().lower(),
        )

    @classmethod
    def _matchesLocked(
        cls, root_key: Optional[str] = None, chat_key: Optional[str] = None
    ) -> bool:
        """Return True under _COND when matching refreshes are queued or in flight."""
        keys = list(cls._PENDING.keys())
        if cls._INFLIGHT is not None:
            keys.append(cls._INFLIGHT)
        for q_root, _q_acct, q_chat in keys:
            r_ok = root_key is None or q_root == root_key
            c_ok = chat_key is None or q_chat == chat_key or q_chat.startswith(chat_key)
            if r_ok and c_ok:
                return True
        return False

    @classmethod
    def setRefreshFn(
        cls, refresh_fn: Optional[Callable[[Dict[str, Any]], None]]
    ) -> Optional[Callable[[Dict[str, Any]], None]]:
        """Install or clear injectable refresh callback and return prior callback."""
        with cls._COND:
            prev = cls._REFRESH_FN
            cls._REFRESH_FN = refresh_fn
            return prev

    @classmethod
    def resetState(cls) -> None:
        """Clear queued refreshes and custom callback for isolated unit tests."""
        with cls._COND:
            cls._PENDING.clear()
            cls._INFLIGHT = None
            cls._REFRESH_FN = None
            cls._COND.notify_all()

    @classmethod
    def hasPending(
        cls, chat_id: Optional[str] = None, projects_root: Optional[Path] = None
    ) -> bool:
        """Return True when matching refreshes are queued or currently running."""
        root_key = str(Path(projects_root).resolve()) if projects_root is not None else None
        clean_cid = str(chat_id or "").strip().lower()
        chat_key = None if (not clean_cid or clean_cid == "latest") else clean_cid
        with cls._COND:
            return cls._matchesLocked(root_key=root_key, chat_key=chat_key)

    @classmethod
    def pendingCount(cls, projects_root: Optional[Path] = None) -> int:
        """Return count of queued and in-flight refresh entries."""
        root_key = str(Path(projects_root).resolve()) if projects_root is not None else None
        with cls._COND:
            keys = list(cls._PENDING.keys())
            if cls._INFLIGHT is not None:
                keys.append(cls._INFLIGHT)
            if root_key is None:
                return len(keys)
            return sum(1 for q_root, _, _ in keys if q_root == root_key)

    @classmethod
    def _runDefaultRefresh(cls, item: Mapping[str, Any]) -> None:
        """Sync Tier-2 IntermediaryStore, HeaderCache, and digest under get_chat_lock."""
        svc = item["service"]
        chat_id = str(item["chat_id"])
        acct = str(item["account"])
        norm_body = item.get("norm_body")
        with svc.get_chat_lock(chat_id):
            qs = getattr(svc, "_qs", None)
            if not qs or svc.qs_paths is None:
                return
            store = qs["GeminiChatMirrorStore"](paths=svc.qs_paths, account=acct)
            if isinstance(norm_body, Mapping):
                store.archive_chat(norm_body, sync_intermediary=True)
            hdr_cls = qs.get("ChatCatalogHeaderCache")
            if hdr_cls is not None:
                hdr_cls.load_headers(svc.qs_paths, [acct], dedup_cross_account=True)
            svc.bundle_chat_digest(chat_id, account=acct, _skip_flush=True)
        from .BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        BridgeConcurrencyCoordinator.bump_workspace_generation()

    @classmethod
    def _drainWorker(cls) -> None:
        """Single-flight daemon thread draining coalesced Tier-2 refresh items."""
        while True:
            with cls._COND:
                if not cls._PENDING:
                    cls._INFLIGHT = None
                    cls._WORKER = None
                    cls._COND.notify_all()
                    return
                key = next(iter(cls._PENDING))
                item = cls._PENDING.pop(key)
                cls._INFLIGHT = key
                runner = cls._REFRESH_FN
            try:
                if runner is not None:
                    runner(item)
                else:
                    cls._runDefaultRefresh(item)
            except Exception:
                pass
            finally:
                with cls._COND:
                    if cls._INFLIGHT == key:
                        cls._INFLIGHT = None
                    cls._COND.notify_all()

    @classmethod
    def enqueue(
        cls,
        service: Any,
        chat_id: str,
        account: str,
        norm_body: Optional[Mapping[str, Any]] = None,
    ) -> bool:
        """Coalesce deferred Tier-2 refresh by (root, account, chat_id) and wake worker."""
        clean_cid = str(chat_id or "").strip()
        if not clean_cid:
            return False
        root = service.paths.projects_root
        key = cls._makeKey(root, account, clean_cid)
        with cls._COND:
            cls._SEQ += 1
            cls._PENDING[key] = {
                "service": service,
                "chat_id": clean_cid,
                "account": str(account or "").strip(),
                "norm_body": dict(norm_body) if isinstance(norm_body, Mapping) else None,
                "seq": cls._SEQ,
            }
            if cls._WORKER is None or not cls._WORKER.is_alive():
                cls._WORKER = threading.Thread(
                    target=cls._drainWorker, name=cls.WORKER_NAME, daemon=True
                )
                cls._WORKER.start()
            cls._COND.notify_all()
        return True

    @classmethod
    def flush(
        cls,
        chat_id: Optional[str] = None,
        projects_root: Optional[Path] = None,
        timeout_sec: float = 10.0,
    ) -> bool:
        """Wait until queued and in-flight Tier-2 refreshes settle within timeout_sec."""
        if threading.current_thread() is cls._WORKER:
            return True
        root_key = str(Path(projects_root).resolve()) if projects_root is not None else None
        clean_cid = str(chat_id or "").strip().lower()
        chat_key = None if (not clean_cid or clean_cid == "latest") else clean_cid
        end_mono = time.monotonic() + max(0.05, float(timeout_sec))
        with cls._COND:
            if cls._PENDING and (cls._WORKER is None or not cls._WORKER.is_alive()):
                cls._WORKER = threading.Thread(
                    target=cls._drainWorker, name=cls.WORKER_NAME, daemon=True
                )
                cls._WORKER.start()
            while cls._matchesLocked(root_key=root_key, chat_key=chat_key):
                rem = end_mono - time.monotonic()
                if rem <= 0:
                    return False
                cls._COND.wait(timeout=min(0.05, rem))
        return True
