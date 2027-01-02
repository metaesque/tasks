"""Atomic store and tab-selector resolver for symbolic Gemini chat aliases."""

import datetime
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter
from .WorkspacePaths import WorkspacePaths


class ChatAliasStore:
    """Persists symbolic chat aliases in .composer_queue/chat_aliases.json."""

    SCHEMA_VERSION = 1
    ALIAS_SLUG_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
    RESERVED_TARGETS = frozenset(
        {"current", "new", "window", "tab", "scope", "latest", "last_focused"}
    )

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths for zero-CWD chat_aliases.json resolution."""
        self.paths = paths

    @staticmethod
    def utcNowIso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def aliasesPath(self) -> Path:
        """Return canonical JSON path at .composer_queue/chat_aliases.json."""
        return (
            self.paths.todo_engine_data_dir
            / ".composer_queue"
            / "chat_aliases.json"
        )

    def loadAliases(self) -> Dict[str, Dict[str, Any]]:
        """Load and sanitize persisted symbolic chat aliases from disk."""
        a_path = self.aliasesPath()
        if not a_path.is_file():
            return {}
        try:
            raw = json.loads(a_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        src = (
            raw.get("aliases")
            if isinstance(raw, dict) and isinstance(raw.get("aliases"), dict)
            else raw
        )
        if not isinstance(src, dict):
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for k, val in src.items():
            slug = str(k or "").strip().lower()
            if (
                not slug
                or not self.ALIAS_SLUG_RE.match(slug)
                or slug in self.RESERVED_TARGETS
            ):
                continue
            entry = self._normalizeSavedEntry(slug, val)
            if entry is not None:
                out[slug] = entry
        return out

    @staticmethod
    def _normalizeSavedEntry(slug: str, val: Any) -> Optional[Dict[str, Any]]:
        if isinstance(val, str) and val.strip():
            v_str = val.strip()
            scope = v_str if v_str.startswith("/") else f"/app/{v_str}"
            cid = (
                scope.rsplit("/app/", 1)[-1].strip("/")
                if "/app/" in scope
                else (None if v_str.startswith("/") else v_str)
            )
            return {
                "alias": slug,
                "chat_id": cid,
                "chat_scope": scope,
                "tab_id": None,
            }
        if not isinstance(val, Mapping):
            return None
        cid = str(val["chat_id"]).strip() if val.get("chat_id") else None
        scope = (
            str(val["chat_scope"]).strip()
            if val.get("chat_scope")
            else (f"/app/{cid}" if cid else None)
        )
        if not cid and scope and "/app/" in scope:
            cid = scope.rsplit("/app/", 1)[-1].strip("/") or None
        r_tid = val.get("tab_id")
        tid = (
            int(str(r_tid))
            if r_tid is not None
            and not isinstance(r_tid, bool)
            and str(r_tid).isdigit()
            else r_tid
        )
        if not (cid or scope or tid is not None):
            return None
        return {
            "alias": slug,
            "chat_id": cid,
            "chat_scope": scope,
            "tab_id": tid,
            "updated_at": str(val.get("updated_at") or ""),
        }

    def saveAliases(self, aliases: Mapping[str, Dict[str, Any]]) -> None:
        """Atomically persist aliases map to chat_aliases.json."""
        a_path = self.aliasesPath()
        a_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "updated_at": self.utcNowIso(),
            "aliases": dict(sorted(aliases.items())),
        }
        AtomicFileWriter.write_json_atomic(a_path, payload)

    def _buildEntry(
        self,
        slug: str,
        chat_id: Optional[str],
        chat_scope: Optional[str],
        tab_id: Optional[Any],
        selector: Optional[Any],
        tabs: Sequence[Mapping[str, Any]],
        tab_resolver: Optional[
            Callable[
                [Any, Sequence[Mapping[str, Any]]],
                Tuple[Optional[Any], Optional[str], str],
            ]
        ],
    ) -> Dict[str, Any]:
        cid = str(chat_id).strip() if chat_id else None
        if cid and cid.lower().startswith(("@chat:", "@transcript:")):
            cid = cid.split(":", 1)[1].strip() or None
        scope = str(chat_scope).strip() if chat_scope else None
        s_tid = (
            str(tab_id).strip()
            if tab_id is not None and not isinstance(tab_id, bool)
            else ""
        )
        tid: Optional[Any] = (
            int(s_tid) if s_tid.isdigit() else (tab_id if s_tid else None)
        )
        sel = (
            str(selector).strip()
            if selector is not None and str(selector).strip()
            else ""
        )
        if sel and not (cid or scope or tid is not None):
            if (
                sel.startswith("#")
                or sel.lower().startswith("tab:")
                or sel.isdigit()
            ):
                if tab_resolver is not None:
                    tid, r_scope, _ = tab_resolver(sel, tabs)
                    scope = r_scope or scope
                elif sel.isdigit():
                    tid = int(sel)
            elif sel.startswith("/"):
                scope = sel
            elif sel.lower().startswith(("@chat:", "@transcript:")):
                cid = sel.split(":", 1)[1].strip() or None
            else:
                cid = sel
        if tid is not None and not scope:
            hit = next(
                (t for t in tabs if str(t.get("tab_id")) == str(tid)), None
            )
            if hit and hit.get("chat_scope") and hit["chat_scope"] != "/app":
                scope = str(hit["chat_scope"])
        if cid and not scope:
            scope = f"/app/{cid}"
        if not cid and scope and "/app/" in scope:
            cid = scope.rsplit("/app/", 1)[-1].strip("/") or None
        if not (cid or scope or tid is not None):
            raise ValueError(
                f"Alias '{slug}' requires chat_id, chat_scope, tab_id, or selector."
            )
        return {
            "alias": slug,
            "chat_id": cid,
            "chat_scope": scope,
            "tab_id": tid,
            "updated_at": self.utcNowIso(),
        }

    def manageAliases(
        self,
        action: str = "aliases",
        alias: Optional[str] = None,
        chat_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        tab_id: Optional[Any] = None,
        selector: Optional[Any] = None,
        tabs: Sequence[Mapping[str, Any]] = (),
        tab_resolver: Optional[
            Callable[
                [Any, Sequence[Mapping[str, Any]]],
                Tuple[Optional[Any], Optional[str], str],
            ]
        ] = None,
    ) -> Dict[str, Any]:
        """Set, delete, or list persistent symbolic chat aliases."""
        op = str(action or "aliases").strip().lower()
        aliases = self.loadAliases()
        if op in ("aliases", "list", "list_aliases"):
            return {"aliases": aliases}
        clean = str(alias or "").strip()
        if clean.lower().startswith("alias:"):
            clean = clean[6:].strip()
        elif clean.startswith("@"):
            clean = clean[1:].strip()
        slug = clean.lower()
        if not slug or not self.ALIAS_SLUG_RE.match(slug) or ".." in slug:
            raise ValueError(
                f"Invalid chat alias {alias!r}; expected [a-z][a-z0-9_.-]{{0,63}}."
            )
        if slug in self.RESERVED_TARGETS:
            raise ValueError(
                f"Reserved target {slug!r} cannot be used as a chat alias."
            )
        if op in (
            "rm",
            "unalias",
            "remove",
            "delete",
            "remove_alias",
            "delete_alias",
        ):
            removed = aliases.pop(slug, None) is not None
            if removed:
                self.saveAliases(aliases)
            return {"alias": slug, "removed": removed, "aliases": aliases}
        if op in ("alias", "set", "set_alias"):
            entry = self._buildEntry(
                slug, chat_id, chat_scope, tab_id, selector, tabs, tab_resolver
            )
            aliases[slug] = entry
            self.saveAliases(aliases)
            return {"alias": slug, "entry": dict(entry), "aliases": aliases}
        raise ValueError(f"Unknown alias action: {action!r}")

    @classmethod
    def validateAttachTarget(
        cls,
        raw_target: Any,
        valid_targets: Sequence[str] = ("new", "current"),
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate [ATTACH] target ('new', 'current', or 'alias:<slug>')."""
        if raw_target is None:
            return "new", None
        if not isinstance(raw_target, str):
            return (
                None,
                "[ATTACH] 'target' must be a string ('new', 'current', or 'alias:<slug>').",
            )
        target = raw_target.strip().lower() or "new"
        if target in valid_targets:
            return target, None
        if target.startswith("alias:"):
            slug = target[6:].strip()
            if not slug or not cls.ALIAS_SLUG_RE.match(slug) or ".." in slug:
                return (
                    None,
                    f"Invalid [ATTACH] alias target {raw_target!r}; "
                    "expected 'alias:<slug>' matching [a-z][a-z0-9_.-]{0,63}.",
                )
            if slug in cls.RESERVED_TARGETS:
                return (
                    None,
                    f"Reserved target {slug!r} cannot be used in [ATTACH] 'alias:<slug>'.",
                )
            return f"alias:{slug}", None
        return (
            None,
            f"Invalid [ATTACH] target {target!r}; "
            "expected 'new', 'current', or 'alias:<slug>'.",
        )

    def resolveTargetAlias(
        self,
        target: str,
        chat_scope: Optional[str],
        tab_id: Optional[Any],
        valid_targets: Sequence[str] = ("current", "new"),
    ) -> Tuple[str, Optional[str], Optional[Any], Optional[str]]:
        """Resolve symbolic target=<alias> into (target, scope, tab_id, slug)."""
        raw_t = str(target or "current").strip()
        low_t = raw_t.lower()
        if not low_t or low_t in valid_targets:
            return (low_t or "current"), chat_scope, tab_id, None
        cand = low_t[6:].strip() if low_t.startswith("alias:") else low_t
        if cand in valid_targets:
            return cand, chat_scope, tab_id, None
        entry = self.loadAliases().get(cand)
        if entry is None:
            raise ValueError(
                f"Unknown chat alias or composer target {raw_t!r}. "
                f"Bind it with 'chatx_ctl.py alias set {cand} <chat_id>' "
                "or POST /composer-queue action='alias'."
            )
        eff_scope = chat_scope or entry.get("chat_scope")
        eff_tab = tab_id if tab_id is not None else entry.get("tab_id")
        return "current", eff_scope, eff_tab, cand

    def matchSwitchSelector(
        self, raw_selector: str, tabs: Sequence[Mapping[str, Any]]
    ) -> Optional[Tuple[Optional[Any], Optional[str], str]]:
        """Match an alias selector against open tabs or return None if unaliased."""
        sel = str(raw_selector or "").strip()
        is_explicit = sel.lower().startswith("alias:")
        cand = (sel[6:].strip() if is_explicit else sel).lower()
        entry = self.loadAliases().get(cand)
        if entry is None:
            if is_explicit:
                raise ValueError(f"Unknown chat alias '{cand}'.")
            return None
        a_tid = entry.get("tab_id")
        a_scope = str(entry.get("chat_scope") or "").strip()
        a_cid = str(entry.get("chat_id") or "").strip()
        if a_tid is not None:
            for tb in tabs:
                if str(tb["tab_id"]) == str(a_tid):
                    return tb["tab_id"], str(tb["chat_scope"]), f"tab:{tb['tab_id']}"
            if not tabs:
                return a_tid, (a_scope or None), f"tab:{a_tid}"
        p_low = (a_scope or a_cid).lower()
        if p_low:
            hits: List[Mapping[str, Any]] = [
                tb
                for tb in tabs
                if str(tb.get("chat_scope") or "").lower() == p_low
                or (
                    p_low.startswith("/app/")
                    and str(tb.get("chat_scope") or "").lower().endswith(p_low)
                )
                or (a_cid and a_cid.lower() in str(tb.get("chat_scope") or "").lower())
                or (a_cid and a_cid.lower() in str(tb.get("url") or "").lower())
            ]
            if len(hits) == 1:
                hit = hits[0]
                return hit["tab_id"], str(hit["chat_scope"]), f"tab:{hit['tab_id']}"
            if not tabs and a_scope:
                return None, a_scope, f"scope:{a_scope}"
        raise ValueError(f"No open Gemini tab matched alias '{cand}'.")

    aliases_path = aliasesPath
    load_aliases = loadAliases
    save_aliases = saveAliases
    manage_aliases = manageAliases
    resolve_target_alias = resolveTargetAlias
    match_switch_selector = matchSwitchSelector
