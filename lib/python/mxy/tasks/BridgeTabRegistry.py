"""Thread-safe per-tab telemetry registry with rolling windows and CPU time."""

from __future__ import annotations

from collections import deque
import datetime
import os
import re
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Sequence, Tuple

EventRow = Tuple[float, bool, float, float, str]


class BridgeTabRegistry:
    """Tracks live Gemini tabs, heartbeats, and 1m/10m/60m command vs poll metrics."""

    WINDOWS_SEC: Tuple[Tuple[str, float], ...] = (("1m", 60.0), ("10m", 600.0), ("60m", 3600.0))
    MAX_WINDOW_SEC: float = 3600.0
    DEFAULT_STALE_SEC: float = 120.0
    MAX_EVENTS_PER_TAB: int = 4096
    MAX_TITLE_CHARS: int = 160
    POLL_ROUTES: frozenset[str] = frozenset({"/status", "/ping", "/tabs"})
    UNSCOPED_KEY: str = "unscoped"
    _SLOT_RE = re.compile(r"^/u/(\d+)(?:/|$)")
    _SESSION_TAB_RE = re.compile(r"^[a-z0-9_-]+:(\d+)$", re.IGNORECASE)
    _ROOT_SCOPE_RE = re.compile(r"^(?:/u/\d+)?/app$")

    def __init__(
        self, stale_sec: float = DEFAULT_STALE_SEC,
        mono_clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        cpu_clock: Callable[[], float] = time.thread_time
    ) -> None:
        """Bind stale TTL and injectable monotonic, wall, and thread CPU clocks."""
        self._lock = threading.RLock()
        self._stale_sec = max(1.0, float(stale_sec))
        self._mono_clock = mono_clock
        self._wall_clock = wall_clock
        self._cpu_clock = cpu_clock
        self._started_mono = float(mono_clock())
        self._started_wall = float(wall_clock())
        self._tabs: Dict[str, Dict[str, Any]] = {}
        self._events: Dict[str, Deque[EventRow]] = {}
        self._last_sync_mono: Optional[float] = None

    @classmethod
    def _normalize_route(cls, raw_route: Any) -> str:
        """Normalize a raw HTTP path or URL fragment into a lowercase route."""
        text = str(raw_route or "/").strip()
        if "?" in text:
            text = text.split("?", 1)[0]
        if "#" in text:
            text = text.split("#", 1)[0]
        if not text.startswith("/"):
            text = "/" + text
        if len(text) > 1:
            text = text.rstrip("/")
        return text.lower()

    @classmethod
    def _normalize_tab_id(
        cls, raw_tab_id: Any = None, session_id: Optional[str] = None
    ) -> Optional[int]:
        """Extract a positive integer tab_id from raw_tab_id or session_id."""
        if raw_tab_id is not None and not isinstance(raw_tab_id, bool):
            try:
                val = int(str(raw_tab_id).strip())
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
        if session_id:
            match = cls._SESSION_TAB_RE.match(str(session_id).strip())
            if match:
                val = int(match.group(1))
                if val > 0:
                    return val
        return None

    @classmethod
    def _normalize_scope(cls, raw_scope: Any = None, raw_url: Any = None) -> str:
        """Normalize a Gemini chat pathname scope without query or trailing slash."""
        candidate = str(raw_scope or "").strip()
        if not candidate and raw_url:
            url_text = str(raw_url).strip()
            if "://" in url_text:
                parts = url_text.split("://", 1)[1].split("/", 1)
                candidate = "/" + parts[1] if len(parts) > 1 else ""
            else:
                candidate = url_text
        if not candidate:
            return ""
        if "?" in candidate:
            candidate = candidate.split("?", 1)[0]
        if "#" in candidate:
            candidate = candidate.split("#", 1)[0]
        if not candidate.startswith("/"):
            candidate = "/" + candidate
        return candidate.rstrip("/") or "/"

    @classmethod
    def _extract_slot(cls, raw_slot: Any = None, scope: str = "") -> Optional[str]:
        """Resolve an optional /u/{N} account slot string from input or scope."""
        if raw_slot is not None and str(raw_slot).strip() != "":
            text = str(raw_slot).strip()
            if text.isdigit():
                return text
        match = cls._SLOT_RE.match(scope or "")
        return match.group(1) if match else None

    @classmethod
    def _clean_text(cls, raw_val: Any, max_len: int = MAX_TITLE_CHARS) -> str:
        """Collapse whitespace and cap a single-line metadata string."""
        text = re.sub(r"\s+", " ", str(raw_val or "")).strip()
        return text[:max_len]

    @staticmethod
    def _coerce_nonneg_int(raw_val: Any) -> Optional[int]:
        """Parse an optional non-negative integer value."""
        if raw_val is None or isinstance(raw_val, bool):
            return None
        try:
            val = int(float(str(raw_val).strip()))
            return val if val >= 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _coerce_nonneg_float(raw_val: Any) -> Optional[float]:
        """Parse an optional non-negative float value."""
        if raw_val is None or isinstance(raw_val, bool):
            return None
        try:
            val = float(str(raw_val).strip())
            return val if val >= 0.0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _utc_iso(epoch_sec: float) -> str:
        """Format epoch seconds as UTC ISO-8601 YYYY-MM-DDTHH:MM:SSZ."""
        dt = datetime.datetime.fromtimestamp(float(epoch_sec), tz=datetime.timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    @classmethod
    def classify_request(cls, method: str, route: str) -> bool:
        """Return True when HTTP method/route is poll traffic rather than command."""
        verb = str(method or "GET").strip().upper()
        if verb == "OPTIONS":
            return True
        norm_route = cls._normalize_route(route)
        return verb in ("GET", "HEAD") and norm_route in cls.POLL_ROUTES

    @classmethod
    def extract_heartbeat_from_query(
        cls, query_params: Optional[Mapping[str, Sequence[str]]]
    ) -> Dict[str, Any]:
        """Extract optional tab title, sprint, and JS-heap fields from query params."""
        if not isinstance(query_params, Mapping):
            return {}

        def _first(key: str) -> Optional[str]:
            vals = query_params.get(key)
            if not vals:
                return None
            return str(vals[0]).strip()

        out: Dict[str, Any] = {}
        str_map = (
            ("title", "title", cls.MAX_TITLE_CHARS), ("sprint_id", "sprint_id", 64),
            ("sprint_status", "sprint_status", 48), ("batch_id", "batch_id", 48),
            ("page_state", "page_state", 48), ("account_slot", "account_slot", 16),
            ("url", "url", 300)
        )
        for q_key, dest, cap in str_map:
            val = _first(q_key)
            if val:
                cleaned = cls._clean_text(val, cap)
                if cleaned:
                    out[dest] = cleaned
        for q_key, dest in (
            ("turn_count", "turn_count"),
            ("kv_tokens", "kv_tokens"),
            ("heap_used_bytes", "js_heap_used_bytes"),
            ("heap_total_bytes", "js_heap_total_bytes"),
            ("heap_limit_bytes", "js_heap_limit_bytes"),
        ):
            parsed = cls._coerce_nonneg_int(_first(q_key))
            if parsed is not None:
                out[dest] = parsed
        for q_key, dest in (
            ("heap_mb", "js_heap_used_mb"),
            ("heap_limit_mb", "js_heap_limit_mb"),
        ):
            parsed_f = cls._coerce_nonneg_float(_first(q_key))
            if parsed_f is not None:
                out[dest] = parsed_f
        return out

    def begin_timing(self) -> Tuple[float, float]:
        """Capture (mono_start, cpu_start) timestamps for an HTTP request."""
        return float(self._mono_clock()), float(self._cpu_clock())

    def _find_or_create_key(self, tab_id: Optional[int], session_id: str, scope: str) -> str:
        """Resolve canonical registry key, merging fallback records into tab_id."""
        if tab_id is not None:
            canon = f"tab:{tab_id}"
            self._merge_fallbacks(canon, tab_id, session_id, scope)
            return canon
        if session_id:
            for key, rec in self._tabs.items():
                if rec.get("tab_id") is not None and rec.get("session_id") == session_id:
                    return key
            return f"sess:{session_id}"
        if scope and not self._ROOT_SCOPE_RE.match(scope):
            matches = [
                k for k, r in self._tabs.items()
                if r.get("tab_id") is not None and r.get("chat_scope") == scope
            ]
            if len(matches) == 1:
                return matches[0]
            return f"scope:{scope}"
        return self.UNSCOPED_KEY

    def _merge_fallbacks(self, target_key: str, tab_id: int, session_id: str, scope: str) -> None:
        """Fold matching session_id or chat_scope fallback entries into target_key."""
        cand_keys: List[str] = []
        if session_id:
            cand_keys.append(f"sess:{session_id}")
        if scope and not self._ROOT_SCOPE_RE.match(scope):
            cand_keys.append(f"scope:{scope}")
        for old_key in cand_keys:
            if old_key == target_key or old_key not in self._tabs:
                continue
            old_rec = self._tabs.pop(old_key)
            old_ev = self._events.pop(old_key, None)
            dst = self._tabs.get(target_key)
            if dst is None:
                old_rec["key"] = target_key
                old_rec["tab_id"] = tab_id
                self._tabs[target_key] = old_rec
            else:
                for field, val in old_rec.items():
                    if field not in ("key", "tab_id") and dst.get(field) in (None, ""):
                        dst[field] = val
                dst["first_seen_mono"] = min(dst["first_seen_mono"], old_rec["first_seen_mono"])
                dst["first_seen_wall"] = min(dst["first_seen_wall"], old_rec["first_seen_wall"])
            if old_ev:
                merged = sorted(
                    list(self._events.get(target_key, ())) + list(old_ev), key=lambda row: row[0]
                )[-self.MAX_EVENTS_PER_TAB :]
                self._events[target_key] = deque(merged, maxlen=self.MAX_EVENTS_PER_TAB)

    def _ensure_record(
        self, key: str, tab_id: Optional[int], now_mono: float, now_wall: float
    ) -> Dict[str, Any]:
        """Return existing tab record or create an initialized entry for key."""
        rec = self._tabs.get(key)
        if rec is None:
            rec = {
                "key": key,
                "tab_id": tab_id,
                "session_id": f"gemx:{tab_id}" if tab_id is not None else "",
                "chat_scope": "",
                "url": "",
                "title": "",
                "account_slot": None,
                "active": False,
                "focused": False,
                "sprint_id": "",
                "sprint_status": "",
                "batch_id": "",
                "page_state": "",
                "turn_count": None,
                "kv_tokens": None,
                "js_heap_used_bytes": None,
                "js_heap_total_bytes": None,
                "js_heap_limit_bytes": None,
                "js_heap_used_mb": None,
                "js_heap_limit_mb": None,
                "first_seen_mono": now_mono,
                "first_seen_wall": now_wall,
                "last_seen_mono": now_mono,
                "last_seen_wall": now_wall,
                "last_route": "",
                "last_status_code": 200,
                "last_cmd_mono": None,
                "last_cmd_wall": None,
                "last_cmd_route": "",
            }
            self._tabs[key] = rec
            self._events.setdefault(key, deque(maxlen=self.MAX_EVENTS_PER_TAB))
        elif tab_id is not None and rec.get("tab_id") is None:
            rec["tab_id"] = tab_id
        return rec

    def _apply_metadata(self, rec: Dict[str, Any], meta: Optional[Mapping[str, Any]]) -> None:
        """Apply normalized heartbeat metadata fields onto a tab record."""
        if not isinstance(meta, Mapping):
            return
        scope = self._normalize_scope(
            meta.get("chat_scope") or meta.get("chatScope"), meta.get("url")
        )
        if scope:
            rec["chat_scope"] = scope
        if meta.get("url"):
            rec["url"] = self._clean_text(meta.get("url"), 300)
        sess = str(meta.get("session_id") or meta.get("sessionId") or "").strip()
        if sess:
            rec["session_id"] = sess
        slot = self._extract_slot(
            meta.get("account_slot") or meta.get("accountSlot"), rec.get("chat_scope") or ""
        )
        if slot is not None:
            rec["account_slot"] = slot
        for src_a, src_b, dst, cap in (
            ("title", "tabTitle", "title", self.MAX_TITLE_CHARS),
            ("sprint_id", "sprintId", "sprint_id", 64),
            ("sprint_status", "sprintStatus", "sprint_status", 48),
            ("batch_id", "batchId", "batch_id", 48),
            ("page_state", "pageState", "page_state", 48),
        ):
            raw = meta.get(src_a) if src_a in meta else meta.get(src_b)
            if raw is not None:
                cleaned = self._clean_text(raw, cap)
                if cleaned or dst in ("sprint_id", "sprint_status", "batch_id"):
                    rec[dst] = cleaned
        for b_key in ("active", "focused"):
            if b_key in meta and isinstance(meta.get(b_key), bool):
                rec[b_key] = bool(meta[b_key])
        for src_a, src_b, dst in (
            ("turn_count", "turnCount", "turn_count"),
            ("kv_tokens", "kvTokens", "kv_tokens"),
        ):
            val = self._coerce_nonneg_int(meta.get(src_a) if src_a in meta else meta.get(src_b))
            if val is not None:
                rec[dst] = val
        self._apply_heap_metadata(rec, meta)

    def _apply_heap_metadata(self, rec: Dict[str, Any], meta: Mapping[str, Any]) -> None:
        """Apply flat or nested JS heap byte/MB fields onto rec."""
        heap = meta.get("js_heap") if isinstance(meta.get("js_heap"), Mapping) else {}
        used_b = self._coerce_nonneg_int(
            meta.get("js_heap_used_bytes") or heap.get("used_bytes") or heap.get("usedJSHeapSize")
            or meta.get("usedJSHeapSize")
        )
        total_b = self._coerce_nonneg_int(
            meta.get("js_heap_total_bytes") or heap.get("total_bytes")
            or heap.get("totalJSHeapSize") or meta.get("totalJSHeapSize")
        )
        limit_b = self._coerce_nonneg_int(
            meta.get("js_heap_limit_bytes") or heap.get("limit_bytes")
            or heap.get("jsHeapSizeLimit") or meta.get("jsHeapSizeLimit")
        )
        used_mb = self._coerce_nonneg_float(
            meta.get("js_heap_used_mb") or heap.get("used_mb") or meta.get("heap_mb")
        )
        limit_mb = self._coerce_nonneg_float(
            meta.get("js_heap_limit_mb") or heap.get("limit_mb") or meta.get("heap_limit_mb")
        )
        mib = 1024.0 * 1024.0
        if used_b is not None:
            rec["js_heap_used_bytes"] = used_b
            rec["js_heap_used_mb"] = round(used_b / mib, 2)
        elif used_mb is not None:
            rec["js_heap_used_mb"] = round(used_mb, 2)
            rec["js_heap_used_bytes"] = int(round(used_mb * mib))
        if total_b is not None:
            rec["js_heap_total_bytes"] = total_b
        if limit_b is not None:
            rec["js_heap_limit_bytes"] = limit_b
            rec["js_heap_limit_mb"] = round(limit_b / mib, 2)
        elif limit_mb is not None:
            rec["js_heap_limit_mb"] = round(limit_mb, 2)
            rec["js_heap_limit_bytes"] = int(round(limit_mb * mib))

    def _prune_events(self, key: str, now_mono: float) -> Deque[EventRow]:
        """Drop rolling events older than MAX_WINDOW_SEC from key's deque."""
        dq = self._events.get(key)
        if dq is None:
            dq = deque(maxlen=self.MAX_EVENTS_PER_TAB)
            self._events[key] = dq
            return dq
        cutoff = now_mono - self.MAX_WINDOW_SEC
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        return dq

    def record_request(
        self, method: str, route: str, *, wall_ms: Optional[float] = None,
        cpu_ms: Optional[float] = None, started_timing: Optional[Tuple[float, float]] = None,
        tab_id: Any = None, session_id: Optional[str] = None, chat_scope: Optional[str] = None,
        status_code: int = 200, heartbeat: Optional[Mapping[str, Any]] = None
    ) -> Dict[str, Any]:
        """Record one HTTP request with wall/CPU ms and optional heartbeat info."""
        now_mono = float(self._mono_clock())
        now_wall = float(self._wall_clock())
        now_cpu = float(self._cpu_clock())
        if wall_ms is None:
            t0 = started_timing[0] if started_timing else now_mono
            wall_ms = max(0.0, (now_mono - float(t0)) * 1000.0)
        else:
            wall_ms = max(0.0, float(wall_ms))
        if cpu_ms is None:
            c0 = started_timing[1] if started_timing else now_cpu
            cpu_ms = max(0.0, (now_cpu - float(c0)) * 1000.0)
        else:
            cpu_ms = max(0.0, float(cpu_ms))

        norm_route = self._normalize_route(route)
        is_poll = self.classify_request(method, norm_route)
        hb_map = heartbeat if isinstance(heartbeat, Mapping) else {}
        sess = str(session_id or hb_map.get("session_id") or "").strip()
        scope = self._normalize_scope(chat_scope or hb_map.get("chat_scope"), hb_map.get("url"))
        norm_tid = self._normalize_tab_id(
            tab_id if tab_id is not None else hb_map.get("tab_id"), sess
        )

        with self._lock:
            key = self._find_or_create_key(norm_tid, sess, scope)
            rec = self._ensure_record(key, norm_tid, now_mono, now_wall)
            rec["last_seen_mono"] = now_mono
            rec["last_seen_wall"] = now_wall
            rec["last_route"] = norm_route
            rec["last_status_code"] = int(status_code)
            if sess:
                rec["session_id"] = sess
            if scope:
                rec["chat_scope"] = scope
                slot = self._extract_slot(None, scope)
                if slot is not None:
                    rec["account_slot"] = slot
            if hb_map:
                self._apply_metadata(rec, hb_map)
            if not is_poll:
                rec["last_cmd_mono"] = now_mono
                rec["last_cmd_wall"] = now_wall
                rec["last_cmd_route"] = norm_route
            dq = self._prune_events(key, now_mono)
            dq.append((now_mono, is_poll, wall_ms, cpu_ms, norm_route))
            return {
                "key": key, "tab_id": rec["tab_id"], "is_poll": is_poll,
                "wall_ms": round(wall_ms, 2), "cpu_ms": round(cpu_ms, 2)
            }

    def update_heartbeat(self, metadata: Mapping[str, Any]) -> Dict[str, Any]:
        """Update tab title, sprint, and JS-heap fields from a tab heartbeat."""
        if not isinstance(metadata, Mapping):
            return {"ok": False, "error": "Heartbeat metadata must be a mapping."}
        now_mono = float(self._mono_clock())
        now_wall = float(self._wall_clock())
        sess = str(metadata.get("session_id") or metadata.get("sessionId") or "").strip()
        scope = self._normalize_scope(
            metadata.get("chat_scope") or metadata.get("chatScope"), metadata.get("url")
        )
        norm_tid = self._normalize_tab_id(
            metadata.get("tab_id") if "tab_id" in metadata else metadata.get("tabId"), sess
        )
        with self._lock:
            key = self._find_or_create_key(norm_tid, sess, scope)
            rec = self._ensure_record(key, norm_tid, now_mono, now_wall)
            rec["last_seen_mono"] = now_mono
            rec["last_seen_wall"] = now_wall
            self._apply_metadata(rec, metadata)
            return self._build_tab_row(key, rec, now_mono)

    def sync_open_tabs(
        self, open_tabs: Sequence[Mapping[str, Any]], last_focused_tab_id: Any = None
    ) -> List[Dict[str, Any]]:
        """Reconcile authoritative open Gemini tabs and prune closed tab records."""
        now_mono = float(self._mono_clock())
        now_wall = float(self._wall_clock())
        focused_id = self._normalize_tab_id(last_focused_tab_id)
        seen_keys: set[str] = set()
        with self._lock:
            for item in open_tabs or ():
                if not isinstance(item, Mapping):
                    continue
                sess = str(item.get("session_id") or item.get("sessionId") or "").strip()
                scope = self._normalize_scope(
                    item.get("chat_scope") or item.get("chatScope"), item.get("url")
                )
                norm_tid = self._normalize_tab_id(
                    item.get("tab_id") if "tab_id" in item else item.get("tabId") or item.get("id"),
                    sess
                )
                if norm_tid is None:
                    continue
                key = self._find_or_create_key(norm_tid, sess, scope)
                rec = self._ensure_record(key, norm_tid, now_mono, now_wall)
                rec["last_seen_mono"] = now_mono
                rec["last_seen_wall"] = now_wall
                self._apply_metadata(rec, item)
                if focused_id is not None:
                    rec["focused"] = norm_tid == focused_id
                seen_keys.add(key)

            for existing_key in list(self._tabs.keys()):
                if existing_key.startswith("tab:") and existing_key not in seen_keys:
                    self._tabs.pop(existing_key, None)
                    self._events.pop(existing_key, None)
            self._last_sync_mono = now_mono
            return [
                self._build_tab_row(k, self._tabs[k], now_mono)
                for k in sorted(seen_keys, key=lambda s: int(s.split(":", 1)[1])) if k in self._tabs
            ]

    @classmethod
    def _empty_bucket(cls) -> Dict[str, Any]:
        """Return a zeroed rolling metric bucket dictionary."""
        return {
            "count": 0,
            "total_wall_ms": 0.0,
            "avg_wall_ms": 0.0,
            "total_cpu_ms": 0.0,
            "avg_cpu_ms": 0.0,
        }

    def _summarize_events(self, key: str, now_mono: float) -> Dict[str, Dict[str, Any]]:
        """Aggregate 1m, 10m, and 60m command and poll metrics for key."""
        dq = self._prune_events(key, now_mono)
        raw: Dict[str, Dict[str, List[float]]] = {
            label: {"commands": [0, 0.0, 0.0], "polls": [0, 0.0, 0.0]}
            for label, _ in self.WINDOWS_SEC
        }
        for ts, is_poll, wall_ms, cpu_ms, _route in dq:
            age = max(0.0, now_mono - ts)
            bucket_name = "polls" if is_poll else "commands"
            for label, win_sec in self.WINDOWS_SEC:
                if age <= win_sec:
                    acc = raw[label][bucket_name]
                    acc[0] += 1
                    acc[1] += wall_ms
                    acc[2] += cpu_ms
        windows: Dict[str, Dict[str, Any]] = {}
        for label, _ in self.WINDOWS_SEC:
            windows[label] = {}
            for kind in ("commands", "polls"):
                cnt, w_sum, c_sum = raw[label][kind]
                windows[label][kind] = {
                    "count": int(cnt),
                    "total_wall_ms": round(w_sum, 2),
                    "avg_wall_ms": round(w_sum / cnt, 2) if cnt else 0.0,
                    "total_cpu_ms": round(c_sum, 2),
                    "avg_cpu_ms": round(c_sum / cnt, 2) if cnt else 0.0,
                }
        return windows

    def _build_tab_row(
        self, key: str, rec: Dict[str, Any], now_mono: float
    ) -> Dict[str, Any]:
        """Serialize one tracked tab entry with staleness and rolling windows."""
        age_sec = max(0.0, now_mono - float(rec["last_seen_mono"]))
        return {
            "key": key,
            "tab_id": rec["tab_id"],
            "session_id": rec["session_id"],
            "chat_scope": rec["chat_scope"],
            "url": rec["url"],
            "title": rec["title"],
            "account_slot": rec["account_slot"],
            "active": bool(rec["active"]),
            "focused": bool(rec["focused"]),
            "stale": age_sec > self._stale_sec,
            "age_sec": round(age_sec, 1),
            "sprint_id": rec["sprint_id"],
            "sprint_status": rec["sprint_status"],
            "batch_id": rec["batch_id"],
            "page_state": rec["page_state"],
            "turn_count": rec["turn_count"],
            "kv_tokens": rec["kv_tokens"],
            "js_heap_used_bytes": rec["js_heap_used_bytes"],
            "js_heap_total_bytes": rec["js_heap_total_bytes"],
            "js_heap_limit_bytes": rec["js_heap_limit_bytes"],
            "js_heap_used_mb": rec["js_heap_used_mb"],
            "js_heap_limit_mb": rec["js_heap_limit_mb"],
            "last_seen_at": self._utc_iso(rec["last_seen_wall"]),
            "last_route": rec["last_route"],
            "last_status_code": rec["last_status_code"],
            "last_cmd_route": rec["last_cmd_route"],
            "last_cmd_at": (
                self._utc_iso(rec["last_cmd_wall"])
                if rec.get("last_cmd_wall") is not None
                else None
            ),
            "windows": self._summarize_events(key, now_mono),
        }

    @classmethod
    def _aggregate_windows(
        cls, rows: Sequence[Mapping[str, Any]]
    ) -> Dict[str, Dict[str, Any]]:
        """Roll up 1m, 10m, and 60m command/poll totals across tab rows."""
        totals: Dict[str, Dict[str, Any]] = {
            label: {"commands": cls._empty_bucket(), "polls": cls._empty_bucket()}
            for label, _ in cls.WINDOWS_SEC
        }
        for row in rows:
            wins = row.get("windows") or {}
            for label, _ in cls.WINDOWS_SEC:
                win = wins.get(label) or {}
                for kind in ("commands", "polls"):
                    src = win.get(kind) or {}
                    dst = totals[label][kind]
                    dst["count"] += int(src.get("count") or 0)
                    dst["total_wall_ms"] += float(src.get("total_wall_ms") or 0.0)
                    dst["total_cpu_ms"] += float(src.get("total_cpu_ms") or 0.0)
        for label, _ in cls.WINDOWS_SEC:
            for kind in ("commands", "polls"):
                dst = totals[label][kind]
                cnt = dst["count"]
                dst["total_wall_ms"] = round(dst["total_wall_ms"], 2)
                dst["total_cpu_ms"] = round(dst["total_cpu_ms"], 2)
                dst["avg_wall_ms"] = round(dst["total_wall_ms"] / cnt, 2) if cnt else 0.0
                dst["avg_cpu_ms"] = round(dst["total_cpu_ms"] / cnt, 2) if cnt else 0.0
        return totals

    def build_tabs_payload(
        self, include_stale: bool = False, include_unscoped: bool = False
    ) -> Dict[str, Any]:
        """Build complete GET /tabs JSON telemetry payload across tracked tabs."""
        now_mono = float(self._mono_clock())
        now_wall = float(self._wall_clock())
        with self._lock:
            all_rows = [
                self._build_tab_row(k, rec, now_mono)
                for k, rec in self._tabs.items()
            ]
        unscoped_row = next(
            (r for r in all_rows if r["key"] == self.UNSCOPED_KEY), None
        )
        scoped_rows = [r for r in all_rows if r["key"] != self.UNSCOPED_KEY]
        live_rows = [r for r in scoped_rows if not r["stale"]]
        stale_count = len(scoped_rows) - len(live_rows)
        selected = list(scoped_rows if include_stale else live_rows)
        if include_unscoped and unscoped_row is not None:
            selected.append(unscoped_row)
        selected.sort(
            key=lambda r: (
                1 if r["key"] == self.UNSCOPED_KEY else 0,
                0 if r["tab_id"] is not None else 1,
                r["tab_id"] if r["tab_id"] is not None else 0,
                r["key"],
            )
        )
        return {
            "ok": True,
            "generated_at": self._utc_iso(now_wall),
            "server_pid": os.getpid(),
            "uptime_sec": round(max(0.0, now_mono - self._started_mono), 1),
            "stale_threshold_sec": self._stale_sec,
            "tab_count": len(live_rows),
            "stale_tab_count": stale_count,
            "tabs": selected,
            "totals": self._aggregate_windows(selected),
            "unscoped_windows": (
                unscoped_row["windows"] if unscoped_row is not None else None
            ),
        }

    def build_status_telemetry(
        self,
        tab_id: Any = None,
        session_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build compact tab_telemetry overlay for GET /status and #gxDot tooltips."""
        now_mono = float(self._mono_clock())
        sess = str(session_id or "").strip()
        scope = self._normalize_scope(chat_scope)
        norm_tid = self._normalize_tab_id(tab_id, sess)
        with self._lock:
            scoped_rows = [
                self._build_tab_row(k, rec, now_mono)
                for k, rec in self._tabs.items()
                if k != self.UNSCOPED_KEY
            ]
            live_rows = [r for r in scoped_rows if not r["stale"]]
            caller_row = None
            if norm_tid is not None and f"tab:{norm_tid}" in self._tabs:
                caller_row = self._build_tab_row(
                    f"tab:{norm_tid}", self._tabs[f"tab:{norm_tid}"], now_mono
                )
            elif sess:
                caller_row = next(
                    (r for r in scoped_rows if r.get("session_id") == sess), None
                )
            elif scope and not self._ROOT_SCOPE_RE.match(scope):
                caller_row = next(
                    (r for r in scoped_rows if r.get("chat_scope") == scope), None
                )
        compact_tab = None
        if caller_row is not None:
            compact_tab = {
                "tab_id": caller_row["tab_id"],
                "title": caller_row["title"],
                "sprint_id": caller_row["sprint_id"],
                "sprint_status": caller_row["sprint_status"],
                "batch_id": caller_row["batch_id"],
                "page_state": caller_row["page_state"],
                "js_heap_used_mb": caller_row["js_heap_used_mb"],
                "js_heap_limit_mb": caller_row["js_heap_limit_mb"],
                "windows": caller_row["windows"],
            }
        return {
            "tab_count": len(live_rows),
            "stale_tab_count": len(scoped_rows) - len(live_rows),
            "tab": compact_tab,
            "server_totals": self._aggregate_windows(live_rows),
        }

    @classmethod
    def handle_get_route(
        cls,
        handler: Any,
        route: str,
        query_params: Optional[Mapping[str, Sequence[str]]] = None,
        origin: str = "",
        registry: Optional["BridgeTabRegistry"] = None,
    ) -> bool:
        """Dispatch GET /tabs on HodoBridgeHandler and return True when matched."""
        if cls._normalize_route(route) != "/tabs":
            return False
        qs = query_params if isinstance(query_params, Mapping) else {}

        def _flag(name: str) -> bool:
            vals = qs.get(name) or ()
            return bool(vals and str(vals[0]).strip().lower() in ("1", "true", "yes"))

        reg = registry
        if reg is None:
            srv = getattr(handler, "server", None)
            reg = getattr(srv, "tab_registry", None)
        if reg is None:
            reg = cls()
        payload = reg.build_tabs_payload(
            include_stale=_flag("include_stale") or _flag("stale"),
            include_unscoped=_flag("include_unscoped"),
        )
        handler._send_json(200, payload, origin=origin)
        return True

    def reset(self) -> None:
        """Clear all tracked tabs and rolling request events for isolated tests."""
        with self._lock:
            self._tabs.clear()
            self._events.clear()
            self._last_sync_mono = None
