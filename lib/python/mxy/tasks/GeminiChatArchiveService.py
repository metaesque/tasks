"""Headless bridge service for mxy.qs Gemini chat archival and @chat:{id} digest packing."""

from pathlib import Path
import re
import stat
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

_PROJECTS_ROOT = Path(__file__).resolve().parents[5]
for _dep_lib in (
    _PROJECTS_ROOT / "core" / "lib" / "python",
    _PROJECTS_ROOT / "qs" / "lib" / "python",
):
    if _dep_lib.is_dir() and str(_dep_lib) not in sys.path:
        sys.path.insert(0, str(_dep_lib))

from .ArchiveRefreshQueue import ArchiveRefreshQueue  # noqa: E402
from .ArchiveTurnStatusLookup import ArchiveTurnStatusLookup  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class GeminiChatArchiveService:
    """Delegates /archive-chat, /archive-turn, GET /workspace-files, and @chat: shorthands to mxy.qs."""

    CHAT_SHORTHAND_RE = re.compile(r"^@(?:chat|transcript):([A-Za-z0-9_.-]{1,128})$", re.IGNORECASE)
    PART_GLOB_TEMPLATE = "chat_{cid}_digest_part*_of_*.md"
    PROSE_DIGEST_HEADER_PREFIX = "# GEMINI COLLABORATION DIGEST — `PROSE`"
    OMITTED_THOUGHTS_MARKER = "**Thoughts:** `omitted`"

    _CHAT_LOCKS_GUARD = threading.Lock()
    _CHAT_LOCKS: Dict[str, threading.RLock] = {}
    _SAFE_CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
    _BLOCK_RECEIPT_LINE_RE = re.compile(
        r"^[ \t]*\[WMC-BLOCK-RECEIPTS(?:\s+[^\r\n\]]+|:[^\r\n\]]+)\][ \t]*$", re.IGNORECASE
    )
    _FENCE_LINE_RE = re.compile(r"^[ \t]*(`{3,6}|~{3,6})")
    _TURN_QUEUE_LOCK = threading.Lock()
    _TURN_QUEUE_COND = threading.Condition(_TURN_QUEUE_LOCK)
    _PENDING_TURNS: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    _INFLIGHT_CHAT: Optional[Tuple[str, str, str]] = None
    _TURN_WORKER: Optional[threading.Thread] = None
    _TURN_SEQ: int = 0

    DEFAULT_DIGEST_MODE = "prose"
    QS_UNAVAILABLE_MSG = (
        "Optional sibling repository 'qs' is not installed; Gemini chat archival is unavailable."
    )

    @classmethod
    def _load_default_qs_backend(cls, projects_root: Path) -> Optional[Dict[str, Any]]:
        """Lazily import mxy.qs classes if sibling qs exists, else return None."""
        cand_qs_lib = projects_root / "qs" / "lib" / "python"
        if cand_qs_lib.is_dir() and str(cand_qs_lib) not in sys.path:
            sys.path.insert(0, str(cand_qs_lib))
        if not (projects_root / "qs").is_dir():
            return None
        try:
            from mxy.qs.ProviderSpec import ProviderSpec
            from mxy.qs.takeout.gemini.Chat import Chat
            from mxy.qs.takeout.gemini.ChatCatalogHeaderCache import ChatCatalogHeaderCache
            from mxy.qs.takeout.gemini.ChatDigestBundler import ChatDigestBundler
            from mxy.qs.takeout.gemini.GeminiChatMirrorStore import GeminiChatMirrorStore
            from mxy.qs.takeout.gemini.Prompt import Prompt
            from mxy.qs.WorkspacePaths import WorkspacePaths as QsWorkspacePaths

            return {
                "Chat": Chat, "ChatCatalogHeaderCache": ChatCatalogHeaderCache,
                "ChatDigestBundler": ChatDigestBundler, "GeminiChatMirrorStore": GeminiChatMirrorStore,
                "Prompt": Prompt, "ProviderSpec": ProviderSpec, "QsWorkspacePaths": QsWorkspacePaths,
            }
        except ImportError:
            return None

    @classmethod
    def get_chat_lock(cls, chat_id: str) -> threading.RLock:
        """Return a reentrant process-wide threading lock scoped to chat_id."""
        norm_key = str(chat_id or "__global__").strip().lower() or "__global__"
        with cls._CHAT_LOCKS_GUARD:
            lock = cls._CHAT_LOCKS.get(norm_key)
            if lock is None:
                lock = threading.RLock()
                cls._CHAT_LOCKS[norm_key] = lock
            return lock

    def __init__(
        self, paths: WorkspacePaths,
        qs_loader: Optional[Callable[[Path], Optional[Dict[str, Any]]]] = None
    ) -> None:
        """Bind todo WorkspacePaths and lazily resolve optional sibling mxy.qs backend."""
        self.paths: WorkspacePaths = paths
        loader = qs_loader or self._load_default_qs_backend
        self._qs: Optional[Dict[str, Any]] = loader(paths.projects_root)
        self.qs_paths: Any = (
            self._qs["QsWorkspacePaths"](projects_root=paths.projects_root)
            if self._qs is not None
            else None
        )

    @classmethod
    def is_chat_shorthand(cls, raw_token: str) -> bool:
        """Return True if raw_token starts with @chat: or @transcript:."""
        cleaned = str(raw_token or "").strip().strip("'").strip('"').lower()
        return cleaned.startswith(("@chat:", "@transcript:"))

    @classmethod
    def parse_chat_shorthand(cls, raw_token: str) -> Tuple[Optional[str], Optional[str]]:
        """Validate @chat/@transcript:{chat_id|latest}; return (selector, error)."""
        cleaned = str(raw_token or "").strip().strip("'").strip('"')
        m = cls.CHAT_SHORTHAND_RE.match(cleaned)
        if not m:
            return (
                None,
                f"Invalid chat shorthand {raw_token!r}; expected @chat:<id> or @transcript:<id>.",
            )
        selector = m.group(1).strip()
        if ".." in selector or selector in (".", ""):
            return None, f"Invalid chat identifier in shorthand {raw_token!r}."
        return selector, None

    def discover_accounts(self) -> List[str]:
        """Discover all account slugs across qs/data/account and qs/data/intermediary/gemini_apps."""
        if self._qs is None or self.qs_paths is None:
            return []
        accounts: List[str] = list(self.qs_paths.discover_accounts())
        inter_root = self.qs_paths.intermediary_stream_dir("gemini_apps")
        if inter_root.is_dir():
            for child in sorted(inter_root.iterdir(), key=lambda p: p.name):
                if child.is_dir() and not child.name.startswith((".", "_")) and child.name not in accounts:
                    accounts.append(child.name)
        return accounts

    def _resolve_store_for_body(self, body: Mapping[str, Any]) -> Any:
        """Instantiate GeminiChatMirrorStore scoped to the verified account in body."""
        assert self._qs is not None
        mirror_cls = self._qs["GeminiChatMirrorStore"]
        acct = mirror_cls.resolve_account_slug(
            self.qs_paths, account=str(body.get("account") or ""),
            account_email=str(body.get("account_email") or ""),
            gaia_user_id=str(body.get("gaia_user_id") or ""),
            url_user_slot=str(body.get("url_user_slot") or "")
        )
        return mirror_cls(paths=self.qs_paths, account=acct)

    @staticmethod
    def _coerce_positive_ms(raw_val: Any) -> Optional[int]:
        """Coerce a millisecond epoch timestamp to a positive int or None."""
        if raw_val is None or isinstance(raw_val, bool):
            return None
        try:
            val = int(round(float(raw_val)))
            return val if val > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _canonicalize_model_hint(raw_model: Any) -> str:
        """Normalize bare Gemini picker labels into provider-qualified hints."""
        clean = re.sub(r"\s+", " ", str(raw_model or "")).strip()
        if not clean or "unverified" in clean.lower():
            return ""
        clean = re.sub(
            r"\s*(?:[\u00b7\u2022|/\u2013\u2014-]|\()\s*"
            r"(?:extra[\s_-]*high|x[\s_-]*high|xhigh|high|medium|med|low|"
            r"non[\s_-]*thinking|fast)\)?\s*$", "", clean, flags=re.IGNORECASE
        ).strip()
        m_inl = re.match(
            r"^(.+?\b(?:carbon|neon|argon|hydrogen|pro|flash|ultra|auto))\s+"
            r"(?:extra[\s_-]*high|x[\s_-]*high|xhigh|high|medium|med|low|"
            r"non[\s_-]*thinking|fast)$",
            clean,
            flags=re.IGNORECASE,
        )
        if m_inl:
            clean = m_inl.group(1).strip()
        slug = re.sub(r"[^a-z0-9]+", "-", clean.lower()).strip("-")
        if not slug or slug in ("unknown", "unknown-model"):
            return ""
        if re.match(
            r"^(?:\d+(?:-\d+)?-(?:carbon|neon|argon|hydrogen|pro|flash|ultra)"
            r"(?:-thinking|-lite)?|auto|carbon|neon|argon|hydrogen|pro|flash|ultra)$",
            slug,
        ):
            return f"gemini-{slug}"
        return clean

    @staticmethod
    def _canonicalize_gear_hint(raw_gear: Any) -> str:
        """Map Gemini UI thinking-picker labels onto canonical gear tokens."""
        compact = re.sub(r"[\s_-]+", "", str(raw_gear or "").strip().strip("[]").upper())
        gear_map = {
            "EXTRAHIGH": "XHIGH", "XHIGH": "XHIGH", "HIGH": "HIGH",
            "MEDIUM": "MED", "MED": "MED", "LOW": "LOW", "MINIMAL": "LOW",
            "FAST": "NONE", "NONTHINKING": "NONE", "NONE": "NONE",
        }
        return gear_map.get(compact, str(raw_gear or "").strip())

    @classmethod
    def _strip_prompt_block_receipts(cls, raw_prompt: Any) -> str:
        """Strip non-fenced [WMC-BLOCK-RECEIPTS ...] lines from user prompt text."""
        src = str(raw_prompt or "")
        if "wmc-block-receipts" not in src.lower():
            return src
        lines = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        kept: List[str] = []
        fence_ch, fence_len, removed = "", 0, False
        for ln in lines:
            m_fence = cls._FENCE_LINE_RE.match(ln)
            if m_fence is not None:
                tok = m_fence.group(1)
                if not fence_ch:
                    fence_ch, fence_len = tok[0], len(tok)
                elif tok[0] == fence_ch and len(tok) >= fence_len and ln.strip() == tok:
                    fence_ch, fence_len = "", 0
                kept.append(ln)
                continue
            if not fence_ch and cls._BLOCK_RECEIPT_LINE_RE.match(ln):
                removed = True
                continue
            kept.append(ln)
        if not removed:
            return src
        while kept and not kept[-1].strip():
            kept.pop()
        return re.sub(r"\n{3,}", "\n\n", "\n".join(kept))

    def _normalize_turn_telemetry(
        self, raw_turn: Mapping[str, Any], fallback_model: Optional[str] = None
    ) -> Dict[str, Any]:
        """Normalize stopwatches, model_slug, prompt_gear, and prompt receipts."""
        norm = dict(raw_turn)
        for p_key in ("prompt_markdown", "prompt"):
            if isinstance(norm.get(p_key), str):
                norm[p_key] = self._strip_prompt_block_receipts(norm[p_key])
        sw_raw = norm.get("stopwatch") if isinstance(norm.get("stopwatch"), Mapping) else {}
        phases = (
            self._coerce_positive_ms(norm.get("staged_at_ms", sw_raw.get("staged_at_ms"))),
            self._coerce_positive_ms(norm.get("sent_at_ms", sw_raw.get("sent_at_ms"))),
            self._coerce_positive_ms(norm.get("first_chunk_at_ms", sw_raw.get("first_chunk_at_ms"))),
            self._coerce_positive_ms(norm.get("completed_at_ms", sw_raw.get("completed_at_ms"))),
        )
        floor_ms: Optional[int] = None
        for key, phase_ms in zip(("staged_at_ms", "sent_at_ms", "first_chunk_at_ms", "completed_at_ms"), phases):
            if phase_ms is not None:
                floor_ms = max(floor_ms, phase_ms) if floor_ms is not None else phase_ms
                norm[key] = floor_ms
            elif key in norm:
                norm[key] = None

        prov_cls = self._qs.get("ProviderSpec") if self._qs else None
        unverified = getattr(prov_cls, "MODEL_UNVERIFIED", "gemini-unverified")
        cand_model = self._canonicalize_model_hint(norm.get("model_slug") or norm.get("model") or fallback_model)
        if prov_cls is not None and cand_model:
            slug = prov_cls.normModelSlug(cand_model)
            if slug and slug != unverified:
                norm["model_slug"] = slug
            else:
                norm.pop("model_slug", None)
        elif not cand_model:
            norm.pop("model_slug", None)

        prompt_cls = self._qs.get("Prompt") if self._qs else None
        raw_gear = norm.get("prompt_gear") or norm.get("gear")
        if raw_gear:
            hint_gear = self._canonicalize_gear_hint(raw_gear)
            clean_gear = (
                prompt_cls.normGear(hint_gear)
                if prompt_cls is not None
                else (hint_gear if hint_gear in ("XHIGH", "HIGH", "MED", "LOW", "NONE") else None)
            )
            if clean_gear:
                norm["prompt_gear"] = clean_gear
                if "gear" in norm:
                    norm["gear"] = clean_gear
        return norm

    @classmethod
    def _has_matching_pending_locked(
        cls, root_key: Optional[str] = None, chat_key: Optional[str] = None
    ) -> bool:
        """Return True under _TURN_QUEUE_COND when matching turns are active."""
        raw_active = getattr(cls, "_ACTIVE_CHATS", None)
        active: List[Tuple[str, str, str]] = (
            list(raw_active) if isinstance(raw_active, list) else []
        )
        if cls._INFLIGHT_CHAT is not None:
            active.append(cls._INFLIGHT_CHAT)
        active.extend((k[0], k[1], k[2]) for k in cls._PENDING_TURNS)
        for q_root, _q_acct, q_chat in active:
            r_ok = root_key is None or q_root == root_key
            c_ok = chat_key is None or q_chat == chat_key or q_chat.startswith(chat_key)
            if r_ok and c_ok:
                return True
        return False

    @classmethod
    def _pop_chat_items_locked(cls, target_chat: Tuple[str, str, str]) -> List[Dict[str, Any]]:
        """Pop and sort all queued turn items matching target_chat."""
        keys = [k for k in cls._PENDING_TURNS if (k[0], k[1], k[2]) == target_chat]
        items = [cls._PENDING_TURNS.pop(k) for k in keys]
        items.sort(key=lambda it: (int(it["ord_kind"]), int(it["ord_idx"]), int(it["seq"])))
        return items

    @classmethod
    def _persist_popped_chat_batch(
        cls, target_chat: Tuple[str, str, str], batch_items: List[Dict[str, Any]]
    ) -> None:
        """Persist coalesced turns for one chat under get_chat_lock and bundle once."""
        if not batch_items:
            return
        svc: "GeminiChatArchiveService" = batch_items[-1]["service"]
        raw_cid, acct = str(batch_items[-1]["chat_id"]), target_chat[1]
        pending, needs_bundle, resolved_cid = list(batch_items), False, raw_cid
        try:
            with cls.get_chat_lock(raw_cid):
                mirror_cls = svc._qs["GeminiChatMirrorStore"] if svc._qs else None
                if mirror_cls is None:
                    return
                store = mirror_cls(paths=svc.qs_paths, account=acct)
                while pending:
                    for item in pending:
                        res = store.archive_turn(item["norm_body"], sync_intermediary=True)
                        resolved_cid = str(res.get("chat_id") or resolved_cid)
                        needs_bundle = needs_bundle or not res.get("aborted")
                    with cls._TURN_QUEUE_COND:
                        pending = cls._pop_chat_items_locked(target_chat)
                if needs_bundle:
                    with cls.get_chat_lock(resolved_cid):
                        svc.bundle_chat_digest(resolved_cid, account=acct, _skip_flush=True)
            from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

            BridgeConcurrencyCoordinator.bump_workspace_generation()
        except Exception:
            pass

    @classmethod
    def _drain_turn_queue_worker(cls) -> None:
        """Single-flight daemon thread draining coalesced /archive-turn items."""
        while True:
            with cls._TURN_QUEUE_COND:
                active_chats = getattr(cls, "_ACTIVE_CHATS", None)
                if not isinstance(active_chats, list):
                    active_chats = []
                    setattr(cls, "_ACTIVE_CHATS", active_chats)
                if not cls._PENDING_TURNS:
                    cls._INFLIGHT_CHAT = None
                    cls._TURN_WORKER = None
                    cls._TURN_QUEUE_COND.notify_all()
                    return
                first_key = next(iter(cls._PENDING_TURNS))
                target_chat = (first_key[0], first_key[1], first_key[2])
                cls._INFLIGHT_CHAT = target_chat
                active_chats.append(target_chat)
                batch_items = cls._pop_chat_items_locked(target_chat)
            try:
                cls._persist_popped_chat_batch(target_chat, batch_items)
            finally:
                with cls._TURN_QUEUE_COND:
                    active_now = getattr(cls, "_ACTIVE_CHATS", None)
                    if isinstance(active_now, list) and target_chat in active_now:
                        active_now.remove(target_chat)
                    if cls._INFLIGHT_CHAT == target_chat:
                        cls._INFLIGHT_CHAT = None
                    cls._TURN_QUEUE_COND.notify_all()

    @classmethod
    def flush_pending_turns(
        cls, chat_id: Optional[str] = None, projects_root: Optional[Path] = None, timeout_sec: float = 10.0
    ) -> bool:
        """Wait until queued /archive-turn writes and Tier-2 refreshes settle."""
        if threading.current_thread() is cls._TURN_WORKER:
            return True
        root_key = str(Path(projects_root).resolve()) if projects_root is not None else None
        clean_cid = str(chat_id or "").strip().lower()
        chat_key = None if (not clean_cid or clean_cid == "latest") else clean_cid
        end_mono = time.monotonic() + max(0.05, float(timeout_sec))
        with cls._TURN_QUEUE_COND:
            if cls._PENDING_TURNS and (cls._TURN_WORKER is None or not cls._TURN_WORKER.is_alive()):
                cls._TURN_WORKER = threading.Thread(
                    target=cls._drain_turn_queue_worker, name="wmc-archive-turn-drain", daemon=True
                )
                cls._TURN_WORKER.start()
            while cls._has_matching_pending_locked(root_key=root_key, chat_key=chat_key):
                rem = end_mono - time.monotonic()
                if rem <= 0:
                    return False
                cls._TURN_QUEUE_COND.wait(timeout=min(0.05, rem))
        return ArchiveRefreshQueue.flush(chat_id=chat_id, projects_root=projects_root, timeout_sec=max(0.05, end_mono - time.monotonic()))

    def _validate_archive_turn_input(
        self, body: Mapping[str, Any]
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[int], Optional[Tuple[int, Dict[str, Any]]]]:
        """Validate POST /archive-turn payload and resolve account slug in RAM."""
        if not isinstance(body, Mapping):
            return None, None, None, (400, {"ok": False, "error": "Request body must be a JSON object."})
        if self._qs is None or self.qs_paths is None:
            return None, None, None, (503, {"ok": False, "available": False, "error": self.QS_UNAVAILABLE_MSG})
        raw_cid = str(body.get("chat_id") or "").strip()
        if not raw_cid:
            return None, None, None, (400, {"ok": False, "error": "Missing required 'chat_id' in /archive-turn."})
        if not self._SAFE_CHAT_ID_RE.match(raw_cid) or ".." in raw_cid or raw_cid == ".":
            return None, None, None, (400, {"ok": False, "error": f"Invalid chat_id: {raw_cid!r}"})
        raw_ti, turn_idx = body.get("turn_index"), None
        if raw_ti is not None:
            if isinstance(raw_ti, bool):
                return None, None, None, (400, {"ok": False, "error": "'turn_index' must be an integer."})
            try:
                turn_idx = int(raw_ti)
            except (TypeError, ValueError):
                return None, None, None, (400, {"ok": False, "error": "'turn_index' must be an integer."})
            if turn_idx < 1:
                return None, None, None, (400, {"ok": False, "error": "'turn_index' must be >= 1."})
        norm_body = self._normalize_turn_telemetry(body)
        if turn_idx is not None:
            norm_body["turn_index"] = turn_idx
        try:
            acct = str(self._qs["GeminiChatMirrorStore"].resolve_account_slug(
                self.qs_paths, account=str(norm_body.get("account") or ""),
                account_email=str(norm_body.get("account_email") or ""),
                gaia_user_id=str(norm_body.get("gaia_user_id") or ""),
                url_user_slot=str(norm_body.get("url_user_slot") or ""),
            ))
        except ValueError as exc:
            return None, None, None, (400, {"ok": False, "error": str(exc)})
        return norm_body, acct, turn_idx, None

    def enqueue_archive_turn(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Coalesce POST /archive-turn latest-wins per (account, chat_id, turn_index)."""
        cls = type(self)
        norm_body, acct, turn_idx, err_resp = self._validate_archive_turn_input(body)
        if err_resp is not None or norm_body is None or acct is None:
            return err_resp or (400, {"ok": False, "error": "Invalid /archive-turn payload."})
        raw_cid = str(norm_body["chat_id"]).strip()
        root_key, chat_key = str(self.paths.projects_root.resolve()), raw_cid.lower()
        with cls._TURN_QUEUE_COND:
            cls._TURN_SEQ += 1
            seq = cls._TURN_SEQ
            slot_key = f"turn:{turn_idx}" if turn_idx is not None else f"auto:{seq}"
            q_key = (root_key, acct, chat_key, slot_key)
            coalesced = q_key in cls._PENDING_TURNS
            cls._PENDING_TURNS[q_key] = {
                "service": self, "chat_id": raw_cid, "norm_body": norm_body,
                "ord_kind": 0 if turn_idx is not None else 1,
                "ord_idx": turn_idx if turn_idx is not None else seq, "seq": seq,
            }
            if cls._TURN_WORKER is None or not cls._TURN_WORKER.is_alive():
                cls._TURN_WORKER = threading.Thread(
                    target=cls._drain_turn_queue_worker, name="wmc-archive-turn-drain", daemon=True
                )
                cls._TURN_WORKER.start()
            cls._TURN_QUEUE_COND.notify_all()
        resp: Dict[str, Any] = {
            "ok": True, "queued": True, "coalesced": coalesced, "chat_id": raw_cid, "account": acct,
            "turn_index": turn_idx, "turn_count": turn_idx if turn_idx is not None else 1,
            "aborted": bool(norm_body.get("aborted", False)), "shorthand": f"@chat:{raw_cid}",
        }
        return 200, ArchiveTurnStatusLookup.enrichResponse(self, resp, raw_cid, account=acct, pending_turn=turn_idx)

    def handle_archive_chat(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Persist mirror files synchronously under get_chat_lock and defer Tier-2 refresh."""
        if not isinstance(body, Mapping):
            return 400, {"ok": False, "error": "Request body must be a JSON object."}
        if self._qs is None or self.qs_paths is None:
            return 503, {"ok": False, "available": False, "error": self.QS_UNAVAILABLE_MSG}
        raw_cid = str(body.get("chat_id") or "").strip()
        if not raw_cid:
            return 400, {"ok": False, "error": "Missing required 'chat_id' in /archive-chat."}
        raw_turns = body.get("turns")
        if raw_turns is not None and not isinstance(raw_turns, list):
            return 400, {"ok": False, "error": "'turns' must be a list of turn objects."}
        norm_body = dict(body)
        top_model = str(body.get("model_slug") or body.get("model") or "").strip() or None
        if isinstance(raw_turns, list):
            norm_body["turns"] = [
                self._normalize_turn_telemetry(t, fallback_model=top_model) if isinstance(t, Mapping) else t
                for t in raw_turns
            ]
        with self.get_chat_lock(raw_cid):
            try:
                store = self._resolve_store_for_body(norm_body)
                res = store.archive_chat(norm_body, sync_intermediary=False)
                res["refresh_queued"] = ArchiveRefreshQueue.enqueue(self, res["chat_id"], store.account, norm_body)
                return 200, ArchiveTurnStatusLookup.enrichResponse(self, res, res["chat_id"], account=store.account)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}

    def handle_archive_turn(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Drain queued turns for chat_id and persist body synchronously under get_chat_lock."""
        norm_body, acct, _turn_idx, err_resp = self._validate_archive_turn_input(body)
        if err_resp is not None or norm_body is None or acct is None:
            return err_resp or (400, {"ok": False, "error": "Invalid /archive-turn payload."})
        raw_cid = str(norm_body["chat_id"]).strip()
        self.flush_pending_turns(chat_id=raw_cid, projects_root=self.paths.projects_root)
        with self.get_chat_lock(raw_cid):
            try:
                assert self._qs is not None
                store = self._qs["GeminiChatMirrorStore"](paths=self.qs_paths, account=acct)
                res = store.archive_turn(norm_body, sync_intermediary=True)
                if not res.get("aborted"):
                    with self.get_chat_lock(res["chat_id"]):
                        self.bundle_chat_digest(res["chat_id"], account=store.account, _skip_flush=True)
                return 200, ArchiveTurnStatusLookup.enrichResponse(self, res, res["chat_id"], account=store.account)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}

    @classmethod
    def handle_post_route(
        cls, paths: WorkspacePaths, route: str, body: Mapping[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch POST /archive-chat or async coalesced POST /archive-turn."""
        svc = cls(paths)
        if route == "/archive-chat":
            return svc.handle_archive_chat(body)
        return svc.enqueue_archive_turn(body)

    def find_archived_chat(
        self, selector: str, account: Optional[str] = None, _skip_flush: bool = False
    ) -> Tuple[Optional[str], Optional[Any], Optional[str]]:
        """Locate an archived Chat by exact/prefix chat_id or 'latest' across accounts."""
        if self._qs is None or self.qs_paths is None:
            return None, None, self.QS_UNAVAILABLE_MSG
        if not _skip_flush:
            self.flush_pending_turns(chat_id=selector, projects_root=self.paths.projects_root)
        mirror_cls = self._qs["GeminiChatMirrorStore"]
        cand_accounts = [account] if account else self.discover_accounts()
        if not cand_accounts:
            return None, None, f"No archived Gemini chats found in qs/data/ for @chat:{selector}."

        clean_sel = str(selector or "").strip().lower()
        if clean_sel == "latest":
            best_key: Optional[Tuple[float, str, str, str]] = None
            for acct in cand_accounts:
                store = mirror_cls(paths=self.qs_paths, account=acct)
                for item in store.list_archived_chats():
                    c_path = item.get("chat_json_path")
                    mtime = c_path.stat().st_mtime if isinstance(c_path, Path) and c_path.is_file() else 0.0
                    cand_key = (mtime, str(item.get("last_turn_at") or ""), str(item.get("chat_id") or ""), acct)
                    if best_key is None or cand_key > best_key:
                        best_key = cand_key
            if best_key is None:
                return None, None, "No archived Gemini chats found in qs/data/ for @chat:latest."
            _, _, win_cid, win_acct = best_key
            loaded = mirror_cls(paths=self.qs_paths, account=win_acct).load_mirrored_chat(win_cid)
            if loaded is None:
                return None, None, "Failed to load latest archived Gemini chat."
            return win_acct, loaded, None

        for acct in cand_accounts:
            store = mirror_cls(paths=self.qs_paths, account=acct)
            try:
                exact = store.load_mirrored_chat(clean_sel)
            except ValueError:
                exact = None
            if exact is not None:
                return acct, exact, None

        prefix_hits: List[Tuple[str, str]] = []
        for acct in cand_accounts:
            store = mirror_cls(paths=self.qs_paths, account=acct)
            for item in store.list_archived_chats():
                cid = str(item.get("chat_id") or "")
                if cid.lower().startswith(clean_sel):
                    prefix_hits.append((acct, cid))
        if len(prefix_hits) == 1:
            hit_acct, hit_cid = prefix_hits[0]
            return hit_acct, mirror_cls(paths=self.qs_paths, account=hit_acct).load_mirrored_chat(hit_cid), None
        if len(prefix_hits) > 1:
            ids_str = ", ".join(cid for _, cid in prefix_hits[:5])
            return None, None, f"Ambiguous @chat:{selector} matched multiple chats ({ids_str})."
        return None, None, f"Archived Gemini chat not found for @chat:{selector}."

    @classmethod
    def _is_fresh_prose_digest(cls, path: Path, source_mtime: float) -> bool:
        """Return True iff path is newer than source_mtime and carries a MODE_PROSE omitted-thoughts header."""
        if not path.is_file():
            return False
        try:
            if path.stat().st_mtime + 1e-6 < source_mtime:
                return False
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                head = fh.read(512)
        except OSError:
            return False
        first_line = head.split("\n", 1)[0].strip()
        return (
            first_line.startswith(cls.PROSE_DIGEST_HEADER_PREFIX)
            and cls.OMITTED_THOUGHTS_MARKER in head
        )

    @staticmethod
    def _is_fresh_digest_stat(path: Path, source_mtime: float) -> bool:
        """Return True via stat-only check when path is a non-empty file fresher than source_mtime."""
        try:
            st = path.stat()
        except OSError:
            return False
        return bool(
            stat.S_ISREG(st.st_mode)
            and st.st_size > 0
            and st.st_mtime + 0.002 >= float(source_mtime or 0.0)
        )

    def _existing_fresh_digest_paths(self, chat_id: str, source_mtime: float) -> List[Path]:
        """Return existing fresh digest file(s) for chat_id using stat-only mtime/size checks."""
        if self.qs_paths is None:
            return []
        b_dir = self.qs_paths.bundles_dir()
        if not b_dir.is_dir():
            return []
        single = b_dir / f"chat_{chat_id}_digest.md"
        if self._is_fresh_digest_stat(single, source_mtime):
            return [single]
        parts = sorted(b_dir.glob(self.PART_GLOB_TEMPLATE.format(cid=chat_id)))
        if parts and all(self._is_fresh_digest_stat(p, source_mtime) for p in parts):
            return parts
        return []

    def bundle_chat_digest(
        self, raw_token_or_id: str, mode: str = DEFAULT_DIGEST_MODE, include_thoughts: bool = False,
        max_tokens: Optional[int] = None, turns_spec: Optional[str] = None,
        account: Optional[str] = None, _skip_flush: bool = False,
    ) -> Tuple[Optional[List[Path]], Optional[str]]:
        """Compile an archived chat into <= 320k-token whole-turn Markdown digest file(s)."""
        if self._qs is None or self.qs_paths is None:
            return None, self.QS_UNAVAILABLE_MSG
        bundler_cls, mirror_cls = self._qs["ChatDigestBundler"], self._qs["GeminiChatMirrorStore"]
        eff_max = bundler_cls.DEFAULT_MAX_TOKENS if max_tokens is None else max_tokens
        selector = raw_token_or_id
        if self.is_chat_shorthand(raw_token_or_id):
            parsed_sel, err = self.parse_chat_shorthand(raw_token_or_id)
            if err is not None or parsed_sel is None:
                return None, err or "Invalid @chat shorthand."
            selector = parsed_sel
        if not _skip_flush:
            self.flush_pending_turns(chat_id=selector, projects_root=self.paths.projects_root)

        pre_key = selector if str(selector or "").strip().lower() != "latest" else "__latest__"
        with self.get_chat_lock(pre_key):
            acct, chat, find_err = self.find_archived_chat(selector, account=account, _skip_flush=True)
            if find_err is not None or chat is None or acct is None:
                return None, find_err or f"Chat not found: {selector}"

            with self.get_chat_lock(chat.chat_id):
                mirror_cls(paths=self.qs_paths, account=acct)
                selected = (
                    bundler_cls.select_chats([chat], min_turns=1, turns_spec=turns_spec)
                    if chat.turns else [(chat, [])]
                )
                parts, _ = bundler_cls.render_digest_parts(
                    selected, account=acct, mode=mode or bundler_cls.MODE_PROSE,
                    collapse_probe_results=True, scope_label=chat.chat_id,
                    include_thoughts=include_thoughts, max_tokens=eff_max,
                )
                from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter

                b_dir = self.qs_paths.bundles_dir()
                b_dir.mkdir(parents=True, exist_ok=True)
                single_path = b_dir / f"chat_{chat.chat_id}_digest.md"
                old_parts = list(b_dir.glob(self.PART_GLOB_TEMPLATE.format(cid=chat.chat_id)))

                written: List[Path] = []
                if len(parts) == 1:
                    for stale_p in old_parts:
                        stale_p.unlink(missing_ok=True)
                    AtomicFileWriter.write_text_atomic(single_path, parts[0])
                    written.append(single_path)
                else:
                    single_path.unlink(missing_ok=True)
                    total_p, expected_names = len(parts), set()
                    for idx, content in enumerate(parts, start=1):
                        p_name = f"chat_{chat.chat_id}_digest_part{idx:02d}_of_{total_p:02d}.md"
                        expected_names.add(p_name)
                        target = b_dir / p_name
                        AtomicFileWriter.write_text_atomic(target, content)
                        written.append(target)
                    for stale_p in old_parts:
                        if stale_p.name not in expected_names:
                            stale_p.unlink(missing_ok=True)
                return written, None

    def expand_shorthand_rels(
        self, raw_token: str
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Expand @chat:{chat_id} or @chat:latest into workspace-relative digest path(s)."""
        selector, p_err = self.parse_chat_shorthand(raw_token)
        if p_err is not None or selector is None:
            return None, p_err
        written, b_err = self.bundle_chat_digest(selector)
        if b_err is not None or not written:
            return None, b_err or f"Failed bundling {raw_token!r}."
        return [self.paths.format_rel(p) for p in written], None

    def list_workspace_chat_entries(self) -> List[Dict[str, Any]]:
        """List already-materialized fresh chat digests in < 10ms via ChatCatalogHeaderCache."""
        if self._qs is None or self.qs_paths is None:
            return []
        root_key = str(self.paths.projects_root.resolve())
        with self._TURN_QUEUE_COND:
            has_pending = self._has_matching_pending_locked(root_key=root_key)
        if has_pending or ArchiveRefreshQueue.hasPending(projects_root=self.paths.projects_root):
            self.flush_pending_turns(projects_root=self.paths.projects_root)
        accounts = self.discover_accounts()
        if not accounts:
            return []
        headers = self._qs["ChatCatalogHeaderCache"].load_headers(
            self.qs_paths, accounts, dedup_cross_account=True
        )
        items: List[Dict[str, Any]] = []
        for hdr in headers:
            cid = str(hdr.get("chat_id") or "").strip()
            if not cid or not hdr.get("is_bundled", True):
                continue
            digest_paths = self._existing_fresh_digest_paths(cid, float(hdr.get("json_mtime") or 0.0))
            if not digest_paths:
                continue
            acct, title_str, turn_cnt = str(hdr.get("account") or ""), str(hdr.get("title") or ""), int(hdr.get("turn_count") or 0)
            for p_idx, d_path in enumerate(digest_paths, start=1):
                items.append({
                    "path": d_path,
                    "extra": {
                        "chat_id": cid, "account": acct, "title": title_str,
                        "turn_count": turn_cnt, "shorthand": f"@chat:{cid}",
                        "part_index": p_idx, "part_count": len(digest_paths),
                    },
                })
        return items

    @classmethod
    def append_workspace_entries(
        cls,
        paths: WorkspacePaths,
        entries: List[Dict[str, Any]],
        seen_rels: Set[str],
        entry_builder: Callable[[WorkspacePaths, Path, str], Optional[Dict[str, Any]]],
    ) -> None:
        """Append archived chat digest files with shorthand metadata into GET /workspace-files."""
        for item in cls(paths).list_workspace_chat_entries():
            cand = item["path"]
            if cand.is_symlink() or not cand.is_file():
                continue
            rel = paths.format_rel(cand)
            if rel in seen_rels:
                continue
            meta = entry_builder(paths, cand, "chat_archive")
            if meta is not None:
                meta.update(item["extra"])
                seen_rels.add(rel)
                entries.append(meta)
