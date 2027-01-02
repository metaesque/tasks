"""Persistent southbound composer stage/send queue, <=78-col receipts, & route helpers."""

import datetime
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.ComposerSprintSeedNormalizer import ComposerSprintSeedNormalizer  # noqa: E402
from mxy.tasks.ChatAliasStore import ChatAliasStore  # noqa: E402


class BridgeComposerQueueService:
    """Manages outbound Gemini composer items, tab claims, and <=78-col receipts."""

    SCHEMA_VERSION = 1
    MAX_BANNER_COLS = 78
    MAX_RETAINED_ITEMS = 200
    DEFAULT_CLAIM_TTL_SEC = 45.0

    STATUS_PENDING = "PENDING"
    STATUS_CLAIMED = "CLAIMED"
    STATUS_DELIVERED = "DELIVERED"
    STATUS_FAILED = "FAILED"
    STATUS_CANCELED = "CANCELED"
    TERMINAL_STATUSES = frozenset({STATUS_DELIVERED, STATUS_FAILED, STATUS_CANCELED})
    VALID_MODES = ("stage", "send")
    VALID_TARGETS = ComposerSprintSeedNormalizer.VALID_TARGETS
    VALID_GEARS = ComposerSprintSeedNormalizer.VALID_GEARS
    _GLOBAL_LOCK = threading.RLock()

    def __init__(
        self, paths: WorkspacePaths, stdout: Optional[Any] = None,
        osascript_runner: Optional[Callable[[List[str]], bool]] = None,
        os_adapter: Optional[OsPlatformAdapter] = None
    ) -> None:
        """Bind WorkspacePaths, optional stdout stream, and cross-OS browser focus seams."""
        self.paths = paths
        self.stdout = stdout
        self.osascript_runner = osascript_runner
        self._explicit_os_adapter = os_adapter is not None
        self.os_adapter = os_adapter or OsPlatformAdapter()
        self.alias_store = ChatAliasStore(paths)

    @staticmethod
    def utc_now_iso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def queue_path(self) -> Path:
        """Return canonical JSON queue path at tasks/data/.composer_queue/composer_queue.json."""
        return self.paths.todo_engine_data_dir / ".composer_queue" / "composer_queue.json"

    def aliases_path(self) -> Path:
        """Return persistent JSON path for .composer_queue/chat_aliases.json."""
        return self.alias_store.aliasesPath()

    def manage_aliases(
        self, action: str = "aliases", alias: Optional[str] = None,
        chat_id: Optional[str] = None, chat_scope: Optional[str] = None,
        tab_id: Optional[Any] = None, selector: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Set, delete, or list persistent symbolic chat aliases."""
        tabs = self.list_tabs()
        with self._GLOBAL_LOCK:
            return self.alias_store.manageAliases(
                action=action, alias=alias, chat_id=chat_id, chat_scope=chat_scope,
                tab_id=tab_id, selector=selector, tabs=tabs,
                tab_resolver=self._resolve_switch_target,
            )

    def _resolve_target_alias(
        self, target: str, chat_scope: Optional[str], tab_id: Optional[Any],
    ) -> Tuple[str, Optional[str], Optional[Any], Optional[str]]:
        with self._GLOBAL_LOCK:
            return self.alias_store.resolveTargetAlias(
                target, chat_scope, tab_id, valid_targets=self.VALID_TARGETS
            )

    @classmethod
    def format_banner_line(cls, prefix: str, detail: str, max_cols: int = MAX_BANNER_COLS) -> str:
        """Format a single single-line notice strictly capped at <= 78 columns."""
        cap = max(32, min(int(max_cols), cls.MAX_BANNER_COLS))
        clean_detail = " ".join((detail or "").split())
        full = f"{prefix}{clean_detail}".rstrip()
        if len(full) <= cap:
            return full
        avail = max(4, cap - len(prefix) - 3)
        return f"{prefix}{clean_detail[:avail].rstrip()}..."[: cap]

    def _emit_line(self, line: str, enabled: bool = True) -> None:
        if not enabled:
            return
        out = self.stdout if self.stdout is not None else sys.stdout
        print(line[: self.MAX_BANNER_COLS], file=out, flush=True)

    def _load_unlocked(self) -> Dict[str, Any]:
        empty = {
            "schema_version": self.SCHEMA_VERSION, "next_seq": 1, "items": [],
            "open_tabs": [], "last_focused_tab_id": None, "tabs_updated_at": "",
        }
        q_path = self.queue_path()
        if not q_path.is_file():
            return dict(empty)
        try:
            raw = json.loads(q_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return dict(empty)
        if not isinstance(raw, dict):
            return dict(empty)
        items = raw.get("items") if isinstance(raw.get("items"), list) else []
        open_tabs = raw.get("open_tabs") if isinstance(raw.get("open_tabs"), list) else []
        max_seq = max((int(it.get("seq") or 0) for it in items if isinstance(it, dict)), default=0)
        return {
            "schema_version": self.SCHEMA_VERSION,
            "next_seq": max(int(raw.get("next_seq") or 1), max_seq + 1),
            "updated_at": raw.get("updated_at") or "",
            "items": [dict(it) for it in items if isinstance(it, dict)],
            "open_tabs": [dict(tb) for tb in open_tabs if isinstance(tb, dict)],
            "last_focused_tab_id": raw.get("last_focused_tab_id"),
            "tabs_updated_at": str(raw.get("tabs_updated_at") or ""),
        }

    @classmethod
    def _strip_terminal_file_contents(cls, items: Sequence[Dict[str, Any]]) -> None:
        """Strip inline file_specs[*].content strings on terminal queue items."""
        for it in items:
            if not isinstance(it, dict) or it.get("status") not in cls.TERMINAL_STATUSES:
                continue
            raw_specs = it.get("file_specs")
            if not isinstance(raw_specs, list):
                continue
            it["file_specs"] = [
                {k: v for k, v in sp.items() if k != "content"}
                if isinstance(sp, dict) and isinstance(sp.get("content"), str)
                else sp
                for sp in raw_specs
            ]

    def _save_unlocked(self, state: Dict[str, Any]) -> None:
        items: List[Dict[str, Any]] = state.get("items") or []
        self._strip_terminal_file_contents(items)
        if len(items) > self.MAX_RETAINED_ITEMS:
            active = [
                it for it in items if it.get("status") not in self.TERMINAL_STATUSES
            ]
            done = [it for it in items if it.get("status") in self.TERMINAL_STATUSES]
            keep_done = max(0, self.MAX_RETAINED_ITEMS - len(active))
            merged = active + done[-keep_done :] if keep_done > 0 else active
            merged.sort(key=lambda r: int(r.get("seq") or 0))
            state["items"] = merged
        state["updated_at"] = self.utc_now_iso()
        q_path = self.queue_path()
        q_path.parent.mkdir(parents=True, exist_ok=True)
        AtomicFileWriter.write_json_atomic(q_path, state)

    def _resolve_file_specs(
        self, files: Optional[Sequence[str]], file_specs: Optional[Sequence[Mapping[str, Any]]], pack_name: Optional[str],
    ) -> List[Dict[str, Any]]:
        return ComposerSprintSeedNormalizer.resolve_file_specs(self.paths, files, file_specs, pack_name)

    @classmethod
    def _normalize_enqueue_fields(
        cls, prompt: str, mode: str, target: str, gear: str,
        resolved_specs: Sequence[Mapping[str, Any]], chat_scope: Optional[str], tab_id: Optional[Any],
    ) -> Tuple[str, str, str, str, Optional[Any], Optional[str], str]:
        return ComposerSprintSeedNormalizer.normalize_enqueue_fields(
            prompt, mode, target, gear, resolved_specs, chat_scope, tab_id
        )

    @staticmethod
    def _prepare_home_row_routing(
        prompt: str, gear: str, model: Optional[str] = None, allow_family_switch: bool = False
    ) -> Tuple[str, str, Optional[str], Optional[str], bool]:
        from mxy.tasks.EmacsPromptExtractor import EmacsPromptExtractor

        hr = EmacsPromptExtractor.parse_home_row_header(prompt or "")
        clean_prompt = hr["prompt_body"] if hr is not None else prompt
        raw_gear = str(gear or "NONE").strip().strip("[]").upper() or "NONE"
        if raw_gear == "MEDIUM":
            raw_gear = "MED"
        eff_gear = hr["effective_gear"] if (hr is not None and raw_gear == "NONE") else raw_gear
        explicit_spec = EmacsPromptExtractor.resolve_home_row_model(model)
        eff_model: Optional[str] = None
        eff_slug: Optional[str] = None
        if explicit_spec is not None:
            eff_model, eff_slug = explicit_spec["model"], explicit_spec["model_slug"]
        elif hr is not None:
            eff_model, eff_slug = hr["model"], hr["model_slug"]
        return clean_prompt, eff_gear, eff_model, eff_slug, bool(allow_family_switch or eff_model)

    @staticmethod
    def _extract_launch_extras(body: Mapping[str, Any]) -> Dict[str, Any]:
        """Extract validated sprint-discovery, warmup, and window metadata."""
        # TODO(mxy): refactor — split BridgeComposerQueueService (732/750L) into mxy.tasks.bridge [when: 2F-3]
        extras: Dict[str, Any] = {}
        if body.get("start_sprint_discovery") or body.get("startSprintDiscovery"):
            extras["start_sprint_discovery"] = True
        raw_warm = body.get("warmup_turn1") if "warmup_turn1" in body else body.get("warmupTurn1")
        if isinstance(raw_warm, bool):
            extras["warmup_turn1"] = raw_warm
        for key, alt in (
            ("sprint_id", "sprintId"), ("title", "title"), ("autonomy_mode", "autonomyMode"),
            ("tier", "tier"), ("spawn_mode", "spawnMode"), ("window_dock", "windowDock"),
        ):
            val = body.get(key) if body.get(key) is not None else body.get(alt)
            if isinstance(val, str) and val.strip():
                extras[key] = val.strip()
        projs = body.get("target_projects")
        if isinstance(projs, list):
            extras["target_projects"] = [str(p).strip() for p in projs if str(p).strip()]
        max_disc = body.get("max_discovery_turns")
        if isinstance(max_disc, int) and not isinstance(max_disc, bool):
            extras["max_discovery_turns"] = max(0, min(3, max_disc))
        for key, alt in (
            ("seed_discovery_state", "seedDiscoveryState"),
            ("window_hints", "windowHints"), ("window_bounds", "windowBounds"),
        ):
            m_val = body.get(key) if body.get(key) is not None else body.get(alt)
            if isinstance(m_val, Mapping):
                extras[key] = dict(m_val)
        return extras

    def enqueue_item(
        self, prompt: str = "", mode: str = "stage", target: str = "current", gear: str = "NONE",
        files: Optional[Sequence[str]] = None, file_specs: Optional[Sequence[Mapping[str, Any]]] = None,
        pack_name: Optional[str] = None, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None,
        focus_browser: bool = False, source_label: str = "cli", emit_stdout: bool = True,
        wave_pack_rel: Optional[str] = None, model: Optional[str] = None, allow_family_switch: bool = False,
        extra_fields: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Validate, persist, and log an outbound stage/send composer queue item."""
        eff_target_in, eff_scope_in, eff_tab_in, alias_slug = self._resolve_target_alias(target, chat_scope, tab_id)
        clean_prompt, prep_gear, eff_model, eff_slug, eff_switch = self._prepare_home_row_routing(
            prompt, gear, model=model, allow_family_switch=allow_family_switch
        )
        raw_warm = extra_fields.get("warmup_turn1") if isinstance(extra_fields, Mapping) else None
        norm = ComposerSprintSeedNormalizer.normalize_enqueue_request(
            self.paths, prompt=clean_prompt, mode=mode, target=eff_target_in, gear=prep_gear,
            files=files, file_specs=file_specs, pack_name=pack_name,
            chat_scope=eff_scope_in, tab_id=eff_tab_in, wave_pack_rel=wave_pack_rel,
            target_alias=alias_slug, warmup_turn1=raw_warm if isinstance(raw_warm, bool) else None,
        )
        eff_mode, eff_target, eff_prompt = norm["mode"], norm["target"], norm["prompt"]
        resolved_specs = norm["file_specs"]
        target_selector = f"alias:{alias_slug}" if alias_slug else norm["target_selector"]
        merged_extras = {**(dict(extra_fields) if extra_fields else {}), **norm["extra_fields"]}
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            seq = int(state["next_seq"])
            state["next_seq"] = seq + 1
            now_iso = self.utc_now_iso()
            record: Dict[str, Any] = {
                "seq": seq, "item_id": f"cmp-{seq:04d}-{secrets.token_hex(3)}",
                "status": self.STATUS_PENDING, "mode": eff_mode, "should_send": eff_mode == "send",
                "target": eff_target, "target_alias": alias_slug, "target_selector": target_selector,
                "gear": norm["gear"], "model": eff_model, "model_slug": eff_slug,
                "allow_family_switch": eff_switch, "prompt": eff_prompt,
                "prompt_bytes": len(eff_prompt.encode("utf-8")), "file_specs": resolved_specs,
                "file_count": len(resolved_specs), "pack_name": norm["pack_name"],
                "chat_scope": norm["chat_scope"], "tab_id": norm["tab_id"],
                "focus_browser": bool(focus_browser), "source_label": str(source_label or "cli"),
                "created_at": now_iso, "updated_at": now_iso, "claimed_at_epoch": None,
                "resolved_tab_id": None, "receipt": None, **merged_extras,
            }
            state["items"].append(record)
            self._save_unlocked(state)
        banner = self.format_banner_line(
            f"  + [composer #{seq}] ",
            f"queued {eff_mode.upper()} -> {target_selector} ({record['prompt_bytes']}B, {len(resolved_specs)} file(s))",
        )
        self._emit_line(banner, enabled=emit_stdout)
        return dict(record)

    def record_open_tabs(
        self, open_tabs: Sequence[Mapping[str, Any]], last_focused_tab_id: Optional[Any] = None
    ) -> List[Dict[str, Any]]:
        """Persist observed open Gemini Chrome tabs from relay heartbeats and return indexed rows."""
        normalized: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()
        for raw_tb in open_tabs or ():
            if not isinstance(raw_tb, Mapping):
                continue
            raw_tid = raw_tb.get("tab_id") if "tab_id" in raw_tb else raw_tb.get("id")
            if raw_tid is None or isinstance(raw_tid, bool):
                continue
            s_tid = str(raw_tid).strip()
            if not s_tid or s_tid in seen_ids:
                continue
            seen_ids.add(s_tid)
            tid_val: Any = int(s_tid) if s_tid.isdigit() else raw_tid
            scope_val = str(raw_tb.get("chat_scope") or raw_tb.get("pathname") or "/app").strip() or "/app"
            entry: Dict[str, Any] = {
                "tab_id": tid_val, "window_id": raw_tb.get("window_id"),
                "active": bool(raw_tb.get("active", False)), "chat_scope": scope_val,
                "title": " ".join(str(raw_tb.get("title") or "").split())[: 120],
                "url": str(raw_tb.get("url") or "").strip(),
            }
            for src_a, src_b, dst in (
                ("sprint_id", "sprintId", "sprint_id"),
                ("sprint_status", "sprintStatus", "sprint_status"),
                ("batch_id", "batchId", "batch_id"),
                ("page_state", "pageState", "page_state"),
                ("turn_count", "turnCount", "turn_count"),
                ("kv_tokens", "kvTokens", "kv_tokens"),
                ("js_heap", "jsHeap", "js_heap"),
                ("js_heap_used_mb", "heap_mb", "js_heap_used_mb"),
                ("js_heap_limit_mb", "heap_limit_mb", "js_heap_limit_mb"),
            ):
                val = raw_tb.get(src_a) if src_a in raw_tb else raw_tb.get(src_b)
                if val is not None:
                    entry[dst] = val
            normalized.append(entry)
        eff_focus = (
            int(str(last_focused_tab_id).strip())
            if last_focused_tab_id is not None and str(last_focused_tab_id).strip().isdigit()
            else last_focused_tab_id
        )
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            state["open_tabs"] = normalized
            if eff_focus is not None or not normalized:
                state["last_focused_tab_id"] = eff_focus
            state["tabs_updated_at"] = self.utc_now_iso()
            self._save_unlocked(state)
        from .BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
        from .HodoBridgeHandler import HodoBridgeHandler

        BridgeRuntimeCoordinator.get_tab_registry(
            self.paths, bridge_cls=HodoBridgeHandler
        ).sync_open_tabs(normalized, last_focused_tab_id=eff_focus)
        return self.list_tabs()

    def list_tabs(self) -> List[Dict[str, Any]]:
        """Return indexed open Gemini Chrome tabs (#1..#N) with active and focus markers."""
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            raw_tabs = list(state.get("open_tabs") or [])
            last_focus = state.get("last_focused_tab_id")
            updated_at = state.get("tabs_updated_at") or ""
        rows: List[Dict[str, Any]] = []
        for idx, tb in enumerate(raw_tabs, 1):
            row: Dict[str, Any] = {
                "index": idx, "selector": f"#{idx}", "tab_id": tb.get("tab_id"),
                "window_id": tb.get("window_id"), "active": bool(tb.get("active", False)),
                "last_focused": last_focus is not None and str(tb.get("tab_id")) == str(last_focus),
                "chat_scope": str(tb.get("chat_scope") or "/app"),
                "title": str(tb.get("title") or ""), "url": str(tb.get("url") or ""),
                "updated_at": updated_at,
            }
            for extra in (
                "sprint_id", "sprint_status", "batch_id", "page_state",
                "turn_count", "kv_tokens", "js_heap", "js_heap_used_mb", "js_heap_limit_mb",
            ):
                if extra in tb and tb.get(extra) is not None:
                    row[extra] = tb[extra]
            rows.append(row)
        return rows

    def format_tabs_lines(self, max_cols: int = MAX_BANNER_COLS) -> List[str]:
        """Format <= 78-column human-readable lines listing open Gemini Chrome tabs."""
        cap = max(40, min(int(max_cols), self.MAX_BANNER_COLS))
        tabs = self.list_tabs()
        if not tabs:
            return ["  [tabs] 0 open Gemini tabs reported by relay."]
        lines = [f"  [tabs] {len(tabs)} open Gemini tab(s) (* = last focused):"]
        for tb in tabs:
            mark = "*" if tb["last_focused"] else ("+" if tb["active"] else " ")
            prefix = f"  {mark} {tb['selector']} tab={tb['tab_id']} "
            title_sfx = f" ({tb['title']})" if tb.get("title") else ""
            detail = f"{tb['chat_scope']}{title_sfx}"
            lines.append(self.format_banner_line(prefix, detail, max_cols=cap))
        return lines

    def _resolve_switch_target(
        self, raw_selector: Any, tabs: Sequence[Mapping[str, Any]]
    ) -> Tuple[Optional[Any], Optional[str], str]:
        sel = str(raw_selector if raw_selector is not None else "").strip()
        if not sel:
            raise ValueError("Tab selector is required (pass #seq, tab_id, alias, or chat_scope).")
        with self._GLOBAL_LOCK:
            alias_hit = self.alias_store.matchSwitchSelector(sel, tabs)
        if alias_hit is not None:
            return alias_hit
        if sel.startswith("#") and sel[1:].isdigit():
            idx_num = int(sel[1:])
            if 1 <= idx_num <= len(tabs):
                hit = tabs[idx_num - 1]
                return hit["tab_id"], str(hit["chat_scope"]), f"tab:{hit['tab_id']}"
            for tb in tabs:
                if str(tb["tab_id"]) == str(idx_num):
                    return tb["tab_id"], str(tb["chat_scope"]), f"tab:{tb['tab_id']}"
            raise ValueError(f"No open Gemini tab {sel} (have {len(tabs)} tab(s)).")
        clean_tab = sel[4:].strip() if sel.lower().startswith("tab:") else sel
        if clean_tab.isdigit():
            num_id = int(clean_tab)
            for tb in tabs:
                if str(tb["tab_id"]) == str(num_id):
                    return tb["tab_id"], str(tb["chat_scope"]), f"tab:{tb['tab_id']}"
            if not tabs:
                return num_id, None, f"tab:{num_id}"
            if not sel.lower().startswith("tab:") and 1 <= num_id <= len(tabs):
                hit = tabs[num_id - 1]
                return hit["tab_id"], str(hit["chat_scope"]), f"tab:{hit['tab_id']}"
            raise ValueError(f"No open Gemini tab matched tab_id={num_id}.")
        q_low = (sel[6:].strip() if sel.lower().startswith("scope:") else sel).lower()
        exact = [tb for tb in tabs if str(tb.get("chat_scope") or "").lower() == q_low]
        matches = exact or [
            tb for tb in tabs
            if q_low in str(tb.get("chat_scope") or "").lower()
            or q_low in str(tb.get("url") or "").lower()
            or q_low in str(tb.get("title") or "").lower()
        ]
        if len(matches) == 1:
            return matches[0]["tab_id"], str(matches[0]["chat_scope"]), f"tab:{matches[0]['tab_id']}"
        if len(matches) > 1:
            cands = ", ".join(f"{m['selector']}({m['chat_scope']})" for m in matches[:4])
            raise ValueError(f"Ambiguous tab selector '{sel}'; matches: {cands}.")
        if not tabs and sel.startswith("/"):
            return None, sel, f"scope:{sel}"
        raise ValueError(f"No open Gemini tab matched selector '{sel}'.")

    def _raise_chrome_window(self) -> bool:
        if self.osascript_runner is not None:
            return self.os_adapter.focus_chrome_window(osascript_runner=self.osascript_runner)
        if not self._explicit_os_adapter and (
            "unittest" in sys.modules or os.environ.get("WMC_DISABLE_OSASCRIPT")
        ):
            return False
        return self.os_adapter.focus_chrome_window()

    def switch_tab(
        self, selector: Any, focus_browser: bool = False, source_label: str = "cli",
        emit_stdout: bool = True
    ) -> Dict[str, Any]:
        """Enqueue a zero-payload Chrome tab switch and optionally raise Google Chrome on macOS."""
        norm_tab, norm_scope, target_selector = self._resolve_switch_target(selector, self.list_tabs())
        raised_os = self._raise_chrome_window() if focus_browser else False
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            seq = int(state["next_seq"])
            state["next_seq"] = seq + 1
            now_iso = self.utc_now_iso()
            record: Dict[str, Any] = {
                "seq": seq, "item_id": f"cmp-{seq:04d}-{secrets.token_hex(3)}",
                "status": self.STATUS_PENDING, "mode": "tab_switch", "should_send": False,
                "target": "current", "target_selector": target_selector, "gear": "NONE",
                "prompt": "", "prompt_bytes": 0, "file_specs": [], "file_count": 0,
                "pack_name": None, "chat_scope": norm_scope, "tab_id": norm_tab,
                "focus_browser": bool(focus_browser), "osascript_raised": raised_os,
                "source_label": str(source_label or "cli"), "created_at": now_iso,
                "updated_at": now_iso, "claimed_at_epoch": None, "resolved_tab_id": norm_tab,
                "receipt": None,
            }
            state["items"].append(record)
            self._save_unlocked(state)
        banner = self.format_banner_line(
            f"  + [tab-switch #{seq}] ",
            f"queued -> {target_selector} ({norm_scope or 'current'}, raise={bool(focus_browser)})",
        )
        self._emit_line(banner, enabled=emit_stdout)
        return dict(record)

    @staticmethod
    def _match_open_tab_for_item(
        item: Mapping[str, Any], open_tabs: Optional[Sequence[Mapping[str, Any]]], last_focused_tab_id: Optional[Any],
    ) -> Tuple[bool, Optional[Any]]:
        if item.get("target") in ("new", "window"):
            return True, last_focused_tab_id
        want_tab, want_scope = item.get("tab_id"), str(item.get("chat_scope") or "").strip()
        if want_tab is not None:
            if open_tabs is None:
                return True, want_tab
            for tb in open_tabs:
                if str(tb.get("tab_id") if "tab_id" in tb else tb.get("id")) == str(want_tab):
                    return True, want_tab
            if not want_scope:
                return False, None
        if want_scope:
            if open_tabs is None:
                return True, last_focused_tab_id
            for tb in open_tabs:
                tb_scope = str(tb.get("chat_scope") or tb.get("pathname") or "")
                tb_url = str(tb.get("url") or "")
                if (
                    tb_scope == want_scope
                    or (want_scope.startswith("/app/") and tb_scope.endswith(want_scope))
                    or (want_scope and want_scope in tb_url)
                ):
                    return True, (tb.get("tab_id") if "tab_id" in tb else tb.get("id"))
            return False, None
        if last_focused_tab_id is not None:
            return True, last_focused_tab_id
        if open_tabs:
            first = open_tabs[0]
            return True, (first.get("tab_id") if "tab_id" in first else first.get("id"))
        return (True, None) if open_tabs is None else (False, None)

    def claim_next_item(
        self, open_tabs: Optional[Sequence[Mapping[str, Any]]] = None,
        last_focused_tab_id: Optional[Any] = None, claim_ttl_sec: float = DEFAULT_CLAIM_TTL_SEC
    ) -> Optional[Dict[str, Any]]:
        """Atomically claim the oldest eligible PENDING or expired-CLAIMED item."""
        now_ep = time.time()
        ttl = max(5.0, float(claim_ttl_sec))
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            for it in state["items"]:
                st = it.get("status")
                expired_claim = (
                    st == self.STATUS_CLAIMED
                    and float(it.get("claimed_at_epoch") or 0.0) + ttl <= now_ep
                )
                if st != self.STATUS_PENDING and not expired_claim:
                    continue
                matched, resolved_tid = self._match_open_tab_for_item(
                    it, open_tabs, last_focused_tab_id
                )
                if not matched:
                    continue
                it["status"] = self.STATUS_CLAIMED
                it["claimed_at_epoch"] = round(now_ep, 3)
                it["resolved_tab_id"] = resolved_tid
                it["updated_at"] = self.utc_now_iso()
                self._save_unlocked(state)
                return dict(it)
        return None

    def record_delivery_receipt(
        self, item_id: str, ok: bool = True, tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None, sent: bool = False, staged: bool = True,
        focused: bool = False, error: Optional[str] = None, emit_stdout: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Record Chrome extension delivery receipt and emit <=78-col stdout line."""
        want_id = str(item_id or "").strip()
        if not want_id:
            return None
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            target_it = next((it for it in state["items"] if str(it.get("item_id") or "") == want_id), None)
            if target_it is None:
                return None
            now_iso = self.utc_now_iso()
            eff_tab = tab_id if tab_id is not None else target_it.get("resolved_tab_id")
            eff_scope = chat_scope or target_it.get("chat_scope") or "/app"
            is_switch = target_it.get("mode") == "tab_switch"
            target_it["status"] = self.STATUS_DELIVERED if ok else self.STATUS_FAILED
            target_it["resolved_tab_id"], target_it["updated_at"] = eff_tab, now_iso
            target_it["receipt"] = {
                "ok": bool(ok), "tab_id": eff_tab, "chat_scope": eff_scope,
                "sent": bool(sent), "staged": False if is_switch else bool(staged),
                "focused": bool(focused), "switched": bool(ok and is_switch),
                "error": str(error) if error else None, "delivered_at": now_iso,
            }
            if ok and eff_tab is not None and is_switch:
                state["last_focused_tab_id"] = eff_tab
                for tb in state.get("open_tabs") or []:
                    tb["active"] = str(tb.get("tab_id")) == str(eff_tab)
            self._save_unlocked(state)
            saved = dict(target_it)
        seq = saved.get("seq")
        if ok:
            verb = "SWITCHED" if saved.get("mode") == "tab_switch" else ("SENT" if sent else "STAGED")
            detail, prefix = f"{verb} tab={eff_tab or '?'} scope={eff_scope}{' [focused]' if focused else ''}", f"  + [receipt #{seq}] "
        else:
            detail, prefix = f"FAILED tab={eff_tab or '?'}: {error or 'delivery error'}", f"  ! [receipt #{seq}] "
        self._emit_line(self.format_banner_line(prefix, detail), enabled=emit_stdout)
        return saved

    def list_items(self, include_terminal: bool = False, limit: int = 50) -> List[Dict[str, Any]]:
        """Return queued composer items filtered by terminal state and bounded by limit."""
        with self._GLOBAL_LOCK:
            items = self._load_unlocked()["items"]
        out = [
            dict(it)
            for it in items
            if include_terminal or it.get("status") not in self.TERMINAL_STATUSES
        ]
        return out[-limit :] if limit > 0 and len(out) > limit else out

    def peek_status_summary(self, max_pending_preview: int = 5) -> Dict[str, Any]:
        """Build lightweight lock-free-friendly composer queue metadata for GET /status."""
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            items, open_tabs = state["items"], state.get("open_tabs") or []
            tabs_updated_at = str(state.get("tabs_updated_at") or "")
        pending = [it for it in items if it.get("status") == self.STATUS_PENDING]
        claimed = [it for it in items if it.get("status") == self.STATUS_CLAIMED]
        keep_keys = (
            "seq", "item_id", "status", "mode", "target", "target_selector",
            "gear", "model", "allow_family_switch", "file_count", "prompt_bytes",
            "focus_browser", "chat_scope", "tab_id",
        )
        compact = lambda rec: {k: rec.get(k) for k in keep_keys}
        return {
            "pending_count": len(pending), "claimed_count": len(claimed), "total_count": len(items),
            "open_tab_count": len(open_tabs), "needs_tab_sync": not bool(tabs_updated_at),
            "next_pending": compact(pending[0]) if pending else None,
            "pending_items": [compact(p) for p in pending[: max(1, max_pending_preview)]],
        }

    @classmethod
    def execute_composer_queue_request(
        cls, paths: WorkspacePaths, body: Mapping[str, Any], stdout: Optional[Any] = None,
        osascript_runner: Optional[Callable[[List[str]], bool]] = None, os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch POST /composer-queue actions (enqueue, claim, receipt, tabs, alias)."""
        svc = cls(paths, stdout=stdout, osascript_runner=osascript_runner, os_adapter=os_adapter)
        action = str(body.get("action") or "peek").strip().lower()
        raw_open_tabs = body.get("open_tabs")
        if isinstance(raw_open_tabs, list):
            svc.record_open_tabs(raw_open_tabs, last_focused_tab_id=body.get("last_focused_tab_id"))
        try:
            if action in ("alias", "set_alias", "rm", "unalias", "remove_alias", "delete_alias", "aliases", "list_aliases"):
                res = svc.manage_aliases(
                    action=action, alias=str(body.get("alias") or body.get("name") or "") or None,
                    chat_id=str(body["chat_id"]).strip() if body.get("chat_id") else None,
                    chat_scope=str(body.get("chat_scope") or body.get("scope") or "").strip() or None,
                    tab_id=body.get("tab_id"), selector=body.get("selector") or body.get("target"),
                )
                return 200, {"ok": True, **res}
            if action == "enqueue":
                item = svc.enqueue_item(
                    prompt=str(body.get("prompt") or ""),
                    mode=str(body.get("mode") or ("send" if body.get("should_send") else "stage")),
                    target=str(body.get("target") or "current"), gear=str(body.get("gear") or "NONE"),
                    files=body.get("files") if isinstance(body.get("files"), list) else None,
                    file_specs=body.get("file_specs") if isinstance(body.get("file_specs"), list) else None,
                    pack_name=str(body["pack_name"]) if body.get("pack_name") else None,
                    chat_scope=str(body["chat_scope"]) if body.get("chat_scope") else None,
                    tab_id=body.get("tab_id"), focus_browser=bool(body.get("focus_browser", False)),
                    source_label=str(body.get("source_label") or "http"),
                    wave_pack_rel=str(body["wave_pack_rel"]) if body.get("wave_pack_rel") else None,
                    model=str(body["model"]).strip() if body.get("model") else None,
                    allow_family_switch=bool(body.get("allow_family_switch") or body.get("allowFamilySwitch")),
                    extra_fields=cls._extract_launch_extras(body),
                )
                return 200, {"ok": True, "item": item, "summary": svc.peek_status_summary()}
            if action == "claim":
                claimed = svc.claim_next_item(
                    open_tabs=raw_open_tabs if isinstance(raw_open_tabs, list) else None,
                    last_focused_tab_id=body.get("last_focused_tab_id"),
                )
                return 200, {"ok": True, "item": claimed}
            if action == "sync_tabs":
                return 200, {"ok": True, "tabs": svc.list_tabs(), "summary": svc.peek_status_summary()}
            if action in ("list_tabs", "tabs"):
                return 200, {"ok": True, "tabs": svc.list_tabs(), "lines": svc.format_tabs_lines(), "summary": svc.peek_status_summary()}
            if action in ("switch_tab", "tab"):
                sel = body.get("selector") or body.get("tab") or body.get("tab_id") or body.get("chat_scope")
                raise_win = bool(body.get("focus_browser") or body.get("raise") or body.get("raise_window"))
                return 200, {"ok": True, "item": svc.switch_tab(sel, focus_browser=raise_win, source_label=str(body.get("source_label") or "http")), "summary": svc.peek_status_summary()}
            if action in ("receipt", "ack"):
                updated = svc.record_delivery_receipt(
                    item_id=str(body.get("item_id") or ""), ok=bool(body.get("ok", True)),
                    tab_id=body.get("tab_id"), chat_scope=str(body["chat_scope"]) if body.get("chat_scope") else None,
                    sent=bool(body.get("sent", False)), staged=bool(body.get("staged", True)),
                    focused=bool(body.get("focused", False)), error=str(body["error"]) if body.get("error") else None,
                )
                return (404, {"ok": False, "error": "Unknown composer item_id."}) if updated is None else (200, {"ok": True, "item": updated})
            if action == "list":
                return 200, {"ok": True, "items": svc.list_items(include_terminal=bool(body.get("include_terminal", False))), "summary": svc.peek_status_summary()}
            if action == "peek":
                return 200, {"ok": True, "summary": svc.peek_status_summary()}
            return 400, {"ok": False, "error": f"Unknown /composer-queue action: {action}"}
        except ValueError as exc:
            err_msg = str(exc)
            raw_tgt = str(body.get("target") or "").strip().lower()
            code = 422 if (action == "enqueue" and raw_tgt.startswith("alias:") and "Unknown chat alias" in err_msg) else 400
            return code, {"ok": False, "error": err_msg}

    @classmethod
    def execute_exec_queue_request(
        cls, paths: WorkspacePaths, body: Mapping[str, Any],
        runner_fn: Optional[Callable[..., Tuple[int, Dict[str, Any]]]] = None,
        headers: Optional[Mapping[str, Any]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch POST /exec-queue actions enforcing host-only token and Origin gates."""
        store = ExecQueueStore(paths)
        store.ensure_auth_token()
        action = str(body.get("action") or "peek").strip().lower()
        if headers is not None:
            from mxy.tasks.BridgeSecurityGateInspector import BridgeSecurityGateInspector

            gate_err = BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(paths, action, headers)
            if gate_err is not None:
                return gate_err
        selector = body.get("selector") if "selector" in body else body.get("exec_id")
        try:
            if action == "enqueue":
                req_mode = body.get("mode") or ("send" if body.get("should_send") or body.get("shouldSend") else None)
                eff_scope = body.get("chat_scope") or body.get("chatScope")
                eff_sess = body.get("session_id") or body.get("sessionId")
                eff_tab = body.get("tab_id") if body.get("tab_id") is not None else body.get("tabId")
                eff_src = body.get("source_label") or body.get("sourceLabel") or "http"
                raw_target: Any = body if (body.get("command") or (body.get("raw_text") and body.get("cwd"))) else (body.get("raw_text") or body)
                item = store.enqueue_block(
                    raw_target, source_label=str(eff_src),
                    chat_scope=str(eff_scope) if eff_scope else None,
                    session_id=str(eff_sess) if eff_sess else None,
                    tab_id=eff_tab, mode=str(req_mode) if req_mode else None,
                )
                return 200, {"ok": True, "item": item, "summary": store.peek_status_summary()}
            if action == "list":
                return 200, {"ok": True, "items": store.list_items(include_terminal=bool(body.get("include_terminal", False))), "summary": store.peek_status_summary()}
            if action == "peek":
                return 200, {"ok": True, "summary": store.peek_status_summary()}
            if action in ("get", "show"):
                item = store.get_item(selector)
                return (200, {"ok": True, "item": item}) if item else (404, {"ok": False, "error": "No matching [EXEC] item found."})
            if action == "skip":
                skipped = store.mark_skipped(selector, reason=str(body.get("reason") or "Skipped by operator."))
                if skipped is None:
                    return 404, {"ok": False, "error": "No PENDING [EXEC] item matched selector."}
                return 200, {"ok": True, "item": skipped, "summary": store.peek_status_summary()}
            if action in ("run", "send", "kill"):
                if runner_fn is not None:
                    return runner_fn(paths, action, body)
                from mxy.tasks.ExecRunner import ExecRunner

                return ExecRunner.execute_http_action(paths, action, body)
            return 400, {"ok": False, "error": f"Unknown /exec-queue action: {action}"}
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
