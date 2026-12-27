"""Explicit sprint supersede and cross-tab continuation parent reconciler."""

import copy
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple


class SprintLedgerSuperseder:
    """Transitions superseded parent sprint ledgers and syncs active_sprint.json."""

    CONT_SUFFIX_RE = re.compile(
        r"^(?:cont(?:inue|inuation)?[-_.]?\d*|part[-_.]?\d+|next[-_.]?\d*"
        r"|rem(?:aining)?[-_.]?\d*|resume[-_.]?\d*|c\d+|p\d+|b\d+[A-Za-z0-9_.-]*)$",
        re.IGNORECASE,
    )
    SPRINT_JSON_CTX_RE = re.compile(r"(?:^|/)sprints/([A-Za-z0-9][A-Za-z0-9_.-]*)\.json$")
    CHAT_SHORTHAND_RE = re.compile(r"^@chat:([A-Za-z0-9_-]{4,})$", re.IGNORECASE)
    SINGLE_PARENT_ID_KEYS = (
        "parent_sprint_id",
        "parentSprintId",
        "continued_from",
        "continuedFrom",
        "continuation_of",
        "continuationOf",
        "supersedes_sprint_id",
        "supersedesSprintId",
        "supersede_sprint_id",
        "origin_sprint_id",
        "originSprintId",
        "replaces_sprint_id",
    )
    MULTI_PARENT_ID_KEYS = ("supersedes", "supersede", "superseded_sprint_ids")
    PARENT_SCOPE_KEYS = (
        "parent_chat_scope",
        "parentChatScope",
        "origin_chat_scope",
        "originChatScope",
        "from_chat_scope",
        "continued_from_chat_scope",
    )
    PARENT_SESSION_KEYS = (
        "parent_session_id",
        "parentSessionId",
        "origin_session_id",
        "originSessionId",
    )

    @classmethod
    def sync_index_statuses(cls, store: Any, index_obj: Dict[str, Any]) -> int:
        """Synchronize sessions and chat_scopes pointer statuses with sprint ledgers."""
        sessions_map = index_obj.setdefault("sessions", {})
        scopes_map = index_obj.setdefault("chat_scopes", {})
        ledger_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        changed = 0
        for holder in (sessions_map, scopes_map):
            if not isinstance(holder, dict):
                continue
            for key, entry in list(holder.items()):
                if isinstance(entry, str):
                    entry = {"sprint_id": entry}
                    holder[key] = entry
                if not isinstance(entry, dict):
                    continue
                sid = store.sanitize_sprint_id(entry.get("sprint_id"))
                if not sid:
                    continue
                if sid not in ledger_cache:
                    ledger_cache[sid] = store.load_ledger(sid)
                led = ledger_cache[sid]
                if not isinstance(led, dict):
                    continue
                led_status = str(led.get("status") or "").strip().upper()
                if led_status and entry.get("status") != led_status:
                    entry["status"] = led_status
                    entry["updated_at"] = str(led.get("updated_at") or store.utc_now_iso())
                    changed += 1
                led_scope = str(led.get("chat_scope") or entry.get("chat_scope") or "").strip()
                if led_scope and not entry.get("chat_scope"):
                    entry["chat_scope"] = led_scope
                    changed += 1
                if (
                    holder is sessions_map
                    and led_scope
                    and isinstance(scopes_map, dict)
                    and led_scope not in scopes_map
                ):
                    scopes_map[led_scope] = copy.deepcopy(entry)
                    changed += 1
        return changed

    @staticmethod
    def _iter_non_terminal_ledgers(store: Any, exclude_id: str) -> List[Dict[str, Any]]:
        """Load non-terminal sprint ledgers on disk excluding exclude_id."""
        sprints_dir = store.paths.sprints_dir
        if not sprints_dir.is_dir():
            return []
        out: List[Dict[str, Any]] = []
        for path in sorted(sprints_dir.glob("*.json")):
            if not path.is_file() or path.name.endswith((".tmp", ".bak")):
                continue
            led = store.load_ledger(path.stem)
            if not isinstance(led, dict):
                continue
            sid = store.sanitize_sprint_id(led.get("sprint_id"))
            status = str(led.get("status") or "").strip().upper()
            if sid and sid != exclude_id and status not in store.TERMINAL_SPRINT_STATUSES:
                out.append(led)
        return out

    @classmethod
    def _extract_explicit_parent_ids(
        cls, store: Any, manifest: Mapping[str, Any], safe_id: str
    ) -> List[str]:
        """Collect explicit parent sprint IDs declared in manifest fields or context."""
        found: List[str] = []

        def add_id(raw_val: Any) -> None:
            sid = store.sanitize_sprint_id(raw_val)
            if sid and sid != safe_id and sid not in found:
                found.append(sid)

        for key in cls.SINGLE_PARENT_ID_KEYS:
            if manifest.get(key):
                add_id(manifest.get(key))
        for key in cls.MULTI_PARENT_ID_KEYS:
            val = manifest.get(key)
            if isinstance(val, str):
                add_id(val)
            elif isinstance(val, Iterable) and not isinstance(val, (bytes, Mapping)):
                for item in val:
                    add_id(item)

        for raw_ctx in manifest.get("context_files") or ():
            tok = str(raw_ctx or "").strip().replace("\\", "/")
            m_sp = cls.SPRINT_JSON_CTX_RE.search(tok)
            if m_sp:
                add_id(m_sp.group(1))
        return found

    @classmethod
    def _extract_chat_slug(cls, scope: str) -> str:
        """Extract lowercase trailing chat slug from a Gemini /app/<slug> path."""
        clean = str(scope or "").split("?")[0].split("#")[0].strip().rstrip("/")
        if not clean or clean.lower().endswith("/app") or clean.lower() == "app":
            return ""
        return clean.rsplit("/", 1)[-1].strip().lower()

    @classmethod
    def _matches_lineage_heuristic(
        cls,
        store: Any,
        manifest: Mapping[str, Any],
        safe_id: str,
        cand_ledger: Mapping[str, Any],
    ) -> bool:
        """Return True when safe_id/manifest is a continuation of cand_ledger."""
        cand_id = str(cand_ledger.get("sprint_id") or "").strip()
        if not cand_id or cand_id == safe_id:
            return False

        low_new, low_old = safe_id.lower(), cand_id.lower()
        for sep in ("-", "_", "."):
            pref = f"{low_old}{sep}"
            if low_new.startswith(pref) and cls.CONT_SUFFIX_RE.match(low_new[len(pref) :]):
                return True

        cand_batches = [
            b for b in (cand_ledger.get("batches") or []) if isinstance(b, Mapping)
        ]
        rem_batches = [
            b for b in cand_batches if str(b.get("status") or "").upper() not in ("DONE", "SKIPPED")
        ]
        done_count = len(cand_batches) - len(rem_batches)

        new_parts = [p for p in re.split(r"[-_.]", low_new) if p]
        old_parts = [p for p in re.split(r"[-_.]", low_old) if p]
        shared_parts = 0
        for a, b in zip(new_parts, old_parts):
            if a != b:
                break
            shared_parts += 1
        shared_len = sum(len(p) for p in new_parts[:shared_parts])
        if shared_parts >= 1 and shared_len >= 3 and len(new_parts) > shared_parts:
            tail_tok = "-".join(new_parts[shared_parts:])
            if cls.CONT_SUFFIX_RE.match(tail_tok):
                for rb in cand_batches:
                    bid = str(rb.get("id") or "").strip().lower()
                    if bid and (bid == tail_tok or bid.startswith(f"{tail_tok}-") or bid.startswith(f"{tail_tok}_")):
                        return True

        title_low = str(manifest.get("title") or "").strip().lower()
        if low_old in title_low and len(low_old) >= 4:
            return True
        if "continuation" in title_low and shared_len >= 4:
            return True

        raw_new_batches = [
            b for b in (manifest.get("batches") or []) if isinstance(b, Mapping)
        ]
        if done_count >= 1 and rem_batches and raw_new_batches and len(raw_new_batches) <= len(rem_batches):
            new_sigs: List[Tuple[str, Tuple[str, ...]]] = []
            for nb in raw_new_batches:
                nb_id = str(nb.get("id") or "").strip().lower()
                nb_files = tuple(store._normalize_rel_list(nb.get("expected_files")))
                if not nb_id or not nb_files:
                    return False
                new_sigs.append((nb_id, nb_files))
            rem_sigs = [
                (
                    str(rb.get("id") or "").strip().lower(),
                    tuple(store._normalize_rel_list(rb.get("expected_files"))),
                )
                for rb in rem_batches
            ]
            if rem_sigs[: len(new_sigs)] == new_sigs or rem_sigs[-len(new_sigs) :] == new_sigs:
                return True
        return False

    @classmethod
    def resolve_parent_sprint_ids(
        cls,
        store: Any,
        manifest: Mapping[str, Any],
        safe_id: str,
        norm_sess: str,
        clean_scope: str,
        active_idx: Mapping[str, Any],
    ) -> List[str]:
        """Identify all parent sprint IDs superseded when safe_id registers."""
        parents: List[str] = []

        def record(raw_sid: Any) -> None:
            sid = store.sanitize_sprint_id(raw_sid)
            if sid and sid != safe_id and sid not in parents:
                parents.append(sid)

        sessions_map = active_idx.get("sessions") if isinstance(active_idx.get("sessions"), Mapping) else {}
        scopes_map = active_idx.get("chat_scopes") if isinstance(active_idx.get("chat_scopes"), Mapping) else {}
        for holder_map, key in ((sessions_map, norm_sess), (scopes_map, clean_scope)):
            if key and key in holder_map:
                entry = holder_map[key]
                record(entry.get("sprint_id") if isinstance(entry, Mapping) else entry)

        for exp_id in cls._extract_explicit_parent_ids(store, manifest, safe_id):
            record(exp_id)

        parent_scopes = {
            str(manifest.get(k) or "").strip()
            for k in cls.PARENT_SCOPE_KEYS
            if str(manifest.get(k) or "").strip()
        }
        parent_sessions = {
            store.normalize_session_id(str(manifest.get(k)).strip(), default_session="")
            for k in cls.PARENT_SESSION_KEYS
            if str(manifest.get(k) or "").strip()
        }
        chat_slugs: Set[str] = set()
        for raw_ctx in manifest.get("context_files") or ():
            m_ch = cls.CHAT_SHORTHAND_RE.match(str(raw_ctx or "").strip())
            if m_ch and m_ch.group(1).lower() != "latest":
                chat_slugs.add(m_ch.group(1).lower())

        for p_sc in parent_scopes:
            if p_sc in scopes_map:
                ent = scopes_map[p_sc]
                record(ent.get("sprint_id") if isinstance(ent, Mapping) else ent)
        for p_ss in parent_sessions:
            if p_ss and p_ss in sessions_map:
                ent = sessions_map[p_ss]
                record(ent.get("sprint_id") if isinstance(ent, Mapping) else ent)

        for cand in cls._iter_non_terminal_ledgers(store, exclude_id=safe_id):
            c_id = str(cand.get("sprint_id") or "")
            c_scope = str(cand.get("chat_scope") or "").strip()
            c_sess = str(cand.get("session_id") or "").strip()
            c_slug = cls._extract_chat_slug(c_scope)
            if (
                (c_scope and c_scope in parent_scopes)
                or (c_sess and c_sess in parent_sessions)
                or (c_slug and any(c_slug == s or c_slug.endswith(s) for s in chat_slugs))
                or cls._matches_lineage_heuristic(store, manifest, safe_id, cand)
            ):
                record(c_id)
        return parents

    @classmethod
    def supersede_for_registration(
        cls,
        store: Any,
        manifest: Mapping[str, Any],
        safe_id: str,
        norm_sess: str,
        clean_scope: str,
        active_idx: Dict[str, Any],
        now_iso: str,
    ) -> List[str]:
        """Transition resolved non-terminal parent sprints to SUPERSEDED on disk."""
        superseded_ids: List[str] = []
        candidates = cls.resolve_parent_sprint_ids(
            store, manifest, safe_id, norm_sess, clean_scope, active_idx
        )
        for old_sid in candidates:
            old_ledger = store.load_ledger(old_sid)
            if not isinstance(old_ledger, dict):
                continue
            cur_status = str(old_ledger.get("status") or "").strip().upper()
            if cur_status not in store.TERMINAL_SPRINT_STATUSES:
                old_ledger.update(
                    {
                        "status": "SUPERSEDED",
                        "superseded_by": safe_id,
                        "superseded_at": now_iso,
                    }
                )
                store.save_ledger(old_ledger)
                superseded_ids.append(old_sid)
            elif cur_status == "SUPERSEDED" and old_ledger.get("superseded_by") == safe_id:
                superseded_ids.append(old_sid)
        return superseded_ids

    @classmethod
    def supersede_sprint(
        cls,
        store: Any,
        sprint_id: str,
        by_sprint_id: str,
        reason: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Mark sprint_id SUPERSEDED by by_sprint_id and sync active_sprint.json."""
        old_id = store.sanitize_sprint_id(sprint_id)
        new_id = store.sanitize_sprint_id(by_sprint_id)
        if not new_id:
            raise ValueError(f"Invalid replacement --by sprint_id: {by_sprint_id!r}")
        if not old_id:
            return None
        if old_id == new_id:
            raise ValueError(f"Sprint {old_id!r} cannot supersede itself.")
        old_ledger = store.load_ledger(old_id)
        if old_ledger is None:
            return None

        now_iso = store.utc_now_iso()
        old_ledger["status"] = "SUPERSEDED"
        old_ledger["superseded_by"] = new_id
        old_ledger["superseded_at"] = now_iso
        if reason is not None and str(reason).strip():
            old_ledger["superseded_reason"] = str(reason).strip()
        store.save_ledger(old_ledger)

        new_ledger = store.load_ledger(new_id)
        if isinstance(new_ledger, dict):
            prev_sup = list(new_ledger.get("superseded_sprint_ids") or [])
            if old_id not in prev_sup:
                new_ledger["superseded_sprint_ids"] = sorted(set(prev_sup) | {old_id})
                store.save_ledger(new_ledger)

        active_idx = store.load_active_index()
        if active_idx.get("latest_sprint_id") == old_id:
            if isinstance(new_ledger, dict):
                active_idx["latest_sprint_id"] = new_id
            else:
                remaining = cls._iter_non_terminal_ledgers(store, exclude_id=old_id)
                if remaining:
                    newest = max(
                        remaining,
                        key=lambda item: float(item.get("updated_epoch") or 0.0),
                    )
                    active_idx["latest_sprint_id"] = newest.get("sprint_id")
        store.save_active_index(active_idx)
        return store.load_ledger(old_id)
