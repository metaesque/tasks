"""Read-only O(1) archived-turn and in-flight saving-turn status lookup for todo."""

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set
from urllib.parse import urlparse

from .WorkspacePaths import WorkspacePaths


class ArchiveTurnStatusLookup:
    """Queries O(1) archived_turns from qs mirrors and merges in-flight saving turns."""

    _APP_PATH_RE = re.compile(r"^(?:/u/\d+)?/app/([A-Za-z0-9_.-]{1,128})(?:/.*)?$", re.IGNORECASE)
    _ROOT_APP_RE = re.compile(r"^(?:/u/\d+)?/app/?$", re.IGNORECASE)
    _SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
    _SLOT_TURN_RE = re.compile(r"^turn:(\d+)$")

    @classmethod
    def extractChatId(cls, raw_scope_or_id: Any = None) -> Optional[str]:
        """Extract a validated Gemini chat_id from a URL, /app/ scope, or bare ID."""
        raw = str(raw_scope_or_id or "").strip()
        if not raw:
            return None
        if "://" in raw:
            raw = urlparse(raw).path or ""
        else:
            raw = raw.split("?", 1)[0].split("#", 1)[0].strip()
        if not raw or cls._ROOT_APP_RE.match(raw):
            return None
        m_path = cls._APP_PATH_RE.match(raw)
        cand = m_path.group(1) if m_path else (raw if "/" not in raw else "")
        if not cand or ".." in cand or cand in (".", "app"):
            return None
        return cand if cls._SAFE_ID_RE.match(cand) else None

    @classmethod
    def pendingSavingTurns(
        cls, paths: WorkspacePaths, chat_id: str, archive_cls: Any = None
    ) -> List[int]:
        """Return sorted positive turn numbers queued in GeminiChatArchiveService."""
        clean_cid = str(chat_id or "").strip().lower()
        if not clean_cid:
            return []
        svc_cls = archive_cls
        if svc_cls is None:
            from .GeminiChatArchiveService import GeminiChatArchiveService

            svc_cls = GeminiChatArchiveService
        cond = getattr(svc_cls, "_TURN_QUEUE_COND", None)
        pending = getattr(svc_cls, "_PENDING_TURNS", None)
        if cond is None or not isinstance(pending, dict):
            return []
        root_key = str(paths.projects_root.resolve())
        found: Set[int] = set()
        with cond:
            for q_key, item in pending.items():
                if not isinstance(q_key, tuple) or len(q_key) < 4:
                    continue
                if q_key[0] != root_key or str(q_key[2]).lower() != clean_cid:
                    continue
                turn_num = cls._extractPendingTurnNum(q_key[3], item)
                if turn_num is not None:
                    found.add(turn_num)
        return sorted(found)

    @classmethod
    def _extractPendingTurnNum(cls, slot_key: Any, item: Any) -> Optional[int]:
        """Extract a 1-based turn index from a pending queue key or item dict."""
        if isinstance(item, dict) and item.get("ord_kind") == 0:
            raw_idx = item.get("ord_idx")
            if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 1:
                return raw_idx
        m_slot = cls._SLOT_TURN_RE.match(str(slot_key or ""))
        if m_slot:
            val = int(m_slot.group(1))
            return val if val >= 1 else None
        return None

    @staticmethod
    def _coerceTurnNums(raw_nums: Any) -> List[int]:
        """Normalize an iterable of turn indices into sorted unique positive ints."""
        if not isinstance(raw_nums, (list, tuple, set)):
            return []
        out = {x for x in raw_nums if isinstance(x, int) and not isinstance(x, bool) and x >= 1}
        return sorted(out)

    @classmethod
    def _readArchivedNumsFromStore(cls, store: Any, chat_id: str) -> List[int]:
        """Read O(1) archived turn numbers from a qs ChatMirrorStore instance."""
        fn = getattr(store, "archivedTurnNums", None) or getattr(store, "archived_turn_nums", None)
        if not callable(fn):
            return []
        try:
            return cls._coerceTurnNums(fn(chat_id))
        except (OSError, ValueError):
            return []

    @classmethod
    def lookupStatus(
        cls,
        paths: WorkspacePaths,
        chat_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        account: str = "",
        expected_total: Optional[int] = None,
        qs_loader: Optional[Callable[[Path], Optional[Dict[str, Any]]]] = None,
        archive_cls: Any = None,
    ) -> Dict[str, Any]:
        """Return O(1) archived_turns and saving_turns status for chat_id or chat_scope."""
        cid = cls.extractChatId(chat_id) or cls.extractChatId(chat_scope)
        if not cid:
            return {
                "chat_id": None,
                "archived_turns": [],
                "saving_turns": [],
                "archived_count": 0,
            }
        saving = cls.pendingSavingTurns(paths, cid, archive_cls=archive_cls)
        svc_cls = archive_cls
        if svc_cls is None:
            from .GeminiChatArchiveService import GeminiChatArchiveService

            svc_cls = GeminiChatArchiveService
        loader = qs_loader or getattr(svc_cls, "_load_default_qs_backend", None)
        qs_mod = loader(paths.projects_root) if callable(loader) else None
        if not isinstance(qs_mod, dict) or "GeminiChatMirrorStore" not in qs_mod:
            return {
                "chat_id": cid,
                "archived_turns": [],
                "saving_turns": saving,
                "archived_count": 0,
            }
        qs_paths = qs_mod["QsWorkspacePaths"](projects_root=paths.projects_root)
        store = qs_mod["GeminiChatMirrorStore"](paths=qs_paths, account=str(account or ""))
        archived = cls._readArchivedNumsFromStore(store, cid)
        result: Dict[str, Any] = {
            "chat_id": cid,
            "archived_turns": archived,
            "saving_turns": saving,
            "archived_count": len(archived),
        }
        if isinstance(expected_total, int) and not isinstance(expected_total, bool) and expected_total >= 0:
            hud_fn = getattr(store, "hudTurnStatus", None) or getattr(store, "hud_turn_status", None)
            if callable(hud_fn):
                try:
                    hud = hud_fn(cid, expected_total=expected_total)
                    if isinstance(hud, dict):
                        result["badge"] = hud.get("badge")
                        result["missing_turns"] = cls._coerceTurnNums(hud.get("missing_turns"))
                except (OSError, ValueError):
                    pass
        return result

    @classmethod
    def enrichResponse(
        cls,
        svc: Any,
        resp: Dict[str, Any],
        chat_id: str,
        account: str = "",
        pending_turn: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Attach O(1) archived_turns and saving_turns onto an archive route response."""
        cid = cls.extractChatId(chat_id) or str(chat_id or "").strip()
        saving_set: Set[int] = set(cls.pendingSavingTurns(svc.paths, cid, archive_cls=type(svc)))
        if isinstance(pending_turn, int) and not isinstance(pending_turn, bool) and pending_turn >= 1:
            saving_set.add(pending_turn)
        archived: List[int] = []
        qs_mod = getattr(svc, "_qs", None)
        qs_paths = getattr(svc, "qs_paths", None)
        if isinstance(qs_mod, dict) and qs_paths is not None and "GeminiChatMirrorStore" in qs_mod and cid:
            store = qs_mod["GeminiChatMirrorStore"](paths=qs_paths, account=str(account or ""))
            archived = cls._readArchivedNumsFromStore(store, cid)
        resp["archived_turns"] = archived
        resp["saving_turns"] = sorted(saving_set)
        resp["archived_count"] = len(archived)
        return resp
