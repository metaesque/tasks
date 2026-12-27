"""Headless server-authoritative sprint ledger and SHA-256 disk reconciler for GemX and OpenClaw."""

import copy
import datetime
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter
from .AtomicFileStager import AtomicFileStager
from .SprintArchetypeValidator import SprintArchetypeValidator
from .SprintLedgerSuperseder import SprintLedgerSuperseder
from .WorkspacePaths import WorkspacePaths


class SprintStateLedger:
    """Manages tasks/data/sprints/<sprint_id>.json, active_sprint.json, and SHA-256 reconciliation."""

    SCHEMA_VERSION = 1
    SAFE_SPRINT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")
    VALID_BATCH_STATUSES = frozenset(
        {"PENDING", "IN_PROGRESS", "READY_FOR_TESTS", "DONE", "SKIPPED", "FAILED"}
    )
    TERMINAL_SPRINT_STATUSES = frozenset({"COMPLETED", "SUPERSEDED", "CANCELLED"})

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths and ensure sprint ledger storage exists on disk."""
        self.paths: WorkspacePaths = paths

    @staticmethod
    def utc_now_iso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @classmethod
    def sanitize_sprint_id(cls, raw_sprint_id: Any) -> Optional[str]:
        """Validate and normalize a safe sprint_id filename stem; return None if invalid."""
        clean = str(raw_sprint_id or "").strip()
        if not clean or ".." in clean or "/" in clean or "\\" in clean:
            return None
        if not cls.SAFE_SPRINT_ID_RE.match(clean):
            slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", clean).strip("-.")
            if not slug or not cls.SAFE_SPRINT_ID_RE.match(slug):
                return None
            return slug
        return clean

    @staticmethod
    def normalize_session_id(
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        default_session: str = "cli:local",
    ) -> str:
        """Normalize transport-agnostic session_id (e.g. gemx:<tab_id> or openclaw:<agent_id>)."""
        raw = str(session_id or "").strip()
        if raw:
            return raw[:160]
        if tab_id is not None and not isinstance(tab_id, bool):
            tab_str = str(tab_id).strip()
            if tab_str:
                return f"gemx:{tab_str}"
        return default_session

    def ledger_path(self, sprint_id: str) -> Optional[Path]:
        """Return contained path tasks/data/sprints/<sprint_id>.json or None on invalid ID."""
        safe_id = self.sanitize_sprint_id(sprint_id)
        if safe_id is None:
            return None
        cand = (self.paths.sprints_dir / f"{safe_id}.json").resolve()
        try:
            cand.relative_to(self.paths.sprints_dir.resolve())
        except ValueError:
            return None
        return cand

    def compute_file_sha256(self, rel_path: str) -> Optional[str]:
        """Compute full 64-hex SHA-256 digest of LF-normalized workspace file, or None if missing."""
        target_p, err = self.paths.resolve_safe_file_target(rel_path)
        if err is not None or target_p is None or not target_p.is_file():
            return None
        try:
            raw_bytes = target_p.read_bytes()
        except OSError:
            return None
        try:
            text = raw_bytes.decode("utf-8")
            norm_bytes = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
            return hashlib.sha256(norm_bytes).hexdigest()
        except UnicodeDecodeError:
            return hashlib.sha256(raw_bytes).hexdigest()

    def _normalize_rel_list(self, raw_files: Optional[Iterable[Any]]) -> List[str]:
        out: List[str] = []
        for item in raw_files or ():
            tok = str(item or "").split("#", 1)[0].strip()
            while tok.startswith("./"):
                tok = tok[2:].strip()
            if not tok:
                continue
            resolved, err = self.paths.resolve_safe_file_target(tok)
            norm_rel = self.paths.format_rel(resolved) if (err is None and resolved) else tok
            if norm_rel not in out:
                out.append(norm_rel)
        return out

    def _normalize_batch_entry(
        self,
        raw_batch: Mapping[str, Any],
        idx: int,
        existing: Optional[Mapping[str, Any]] = None,
        default_run_tests: bool = True,
        default_hook: Optional[str] = None,
    ) -> Dict[str, Any]:
        prev = dict(existing) if isinstance(existing, Mapping) else {}
        batch_id = str(raw_batch.get("id") or prev.get("id") or str(idx + 1)).strip()
        expected = self._normalize_rel_list(
            raw_batch.get("expected_files") if "expected_files" in raw_batch else prev.get("expected_files")
        )
        raw_status = str(raw_batch.get("status") or prev.get("status") or "PENDING").upper()
        status = raw_status if raw_status in self.VALID_BATCH_STATUSES else "PENDING"
        run_tests = (
            bool(raw_batch["run_tests"])
            if "run_tests" in raw_batch and raw_batch["run_tests"] is not None
            else bool(prev.get("run_tests", default_run_tests))
        )
        raw_hk = raw_batch.get("post_batch_hook") if "post_batch_hook" in raw_batch else prev.get("post_batch_hook")
        hk, hk_err = SprintArchetypeValidator.normalize_post_batch_hook(raw_hk)
        eff_hook = hk if (hk_err is None and hk) else default_hook
        entry: Dict[str, Any] = {
            "id": batch_id,
            "title": str(raw_batch.get("title") or raw_batch.get("name") or prev.get("title") or f"Batch {batch_id}"),
            "gear": str(raw_batch.get("gear") or prev.get("gear") or "MED").upper(),
            "expected_files": expected, "run_tests": run_tests,
            "prompt": str(raw_batch.get("prompt") or prev.get("prompt") or ""), "status": status,
            "baseline_digests": dict(prev.get("baseline_digests") or {}),
            "current_digests": dict(prev.get("current_digests") or {}),
            "external_writes": list(prev.get("external_writes") or []),
            "tests_passed": bool(prev.get("tests_passed", False)),
            "started_at": prev.get("started_at"), "completed_at": prev.get("completed_at"),
        }
        if eff_hook:
            entry["post_batch_hook"] = eff_hook
        return entry

    def load_active_index(self) -> Dict[str, Any]:
        """Load tasks/data/active_sprint.json or return an empty index structure."""
        idx_path = self.paths.active_sprint_path
        if idx_path.is_file():
            try:
                loaded = json.loads(idx_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    loaded.setdefault("schema_version", self.SCHEMA_VERSION)
                    loaded.setdefault("latest_sprint_id", None)
                    loaded.setdefault("sessions", {})
                    loaded.setdefault("chat_scopes", {})
                    self._sync_index_statuses(loaded)
                    return loaded
            except Exception:
                pass
        return {
            "schema_version": self.SCHEMA_VERSION,
            "updated_at": self.utc_now_iso(),
            "latest_sprint_id": None,
            "sessions": {},
            "chat_scopes": {},
        }

    def save_active_index(self, index_obj: Dict[str, Any]) -> None:
        """Persist tasks/data/active_sprint.json atomically with synced scope statuses."""
        self.paths.todo_engine_data_dir.mkdir(parents=True, exist_ok=True)
        self._sync_index_statuses(index_obj)
        index_obj["updated_at"] = self.utc_now_iso()
        workspace.AtomicFileWriter.write_json_atomic(self.paths.active_sprint_path, index_obj, indent=2)

    def _sync_index_statuses(self, index_obj: Dict[str, Any]) -> int:
        """Synchronize sessions and chat_scopes pointer statuses with sprint ledgers."""
        return SprintLedgerSuperseder.sync_index_statuses(self, index_obj)

    def load_ledger(self, sprint_id: str) -> Optional[Dict[str, Any]]:
        """Load tasks/data/sprints/<sprint_id>.json if present and valid, else None."""
        p = self.ledger_path(sprint_id)
        if p is None or not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def save_ledger(self, ledger: Dict[str, Any]) -> Path:
        """Persist a sprint ledger dictionary atomically to tasks/data/sprints/<sprint_id>.json."""
        sprint_id = self.sanitize_sprint_id(ledger.get("sprint_id"))
        if not sprint_id:
            raise ValueError(f"Invalid sprint_id in ledger: {ledger.get('sprint_id')!r}")
        self.paths.sprints_dir.mkdir(parents=True, exist_ok=True)
        out_p = self.ledger_path(sprint_id)
        assert out_p is not None
        ledger["sprint_id"] = sprint_id
        ledger["updated_at"] = self.utc_now_iso()
        ledger["updated_epoch"] = round(time.time(), 3)
        workspace.AtomicFileWriter.write_json_atomic(out_p, ledger, indent=2)
        return out_p

    def resolve_active_ledger(
        self, sprint_id: Optional[str] = None, session_id: Optional[str] = None,
        tab_id: Optional[Any] = None, chat_scope: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Locate ledger by explicit sprint_id or exact chat_scope before CLI fallback."""
        clean_scope = str(chat_scope or "").strip()
        if sprint_id is not None and str(sprint_id).strip():
            safe_id = self.sanitize_sprint_id(sprint_id)
            direct = self.load_ledger(safe_id) if safe_id else None
            return self._adopt_continuation_ledger(direct, session_id, tab_id, clean_scope) if direct else None
        idx = self.load_active_index()
        if clean_scope:
            by_scope = self._find_ledger_by_chat_scope(clean_scope, idx)
            if by_scope is not None:
                return by_scope
        sessions = idx.get("sessions") if isinstance(idx.get("sessions"), dict) else {}
        if session_id or tab_id is not None:
            norm_sess = self.normalize_session_id(session_id, tab_id, default_session="")
            s_rec = sessions.get(norm_sess) if norm_sess else None
            cand_id = (s_rec.get("sprint_id") if isinstance(s_rec, dict) else s_rec) if s_rec else None
            found = self.load_ledger(str(cand_id)) if cand_id else None
            if (
                found is not None and str(found.get("session_id") or "") == norm_sess
                and self._scopes_compatible(found.get("chat_scope", ""), clean_scope, True)
            ):
                return found
            if clean_scope or (norm_sess and not norm_sess.startswith("cli:")):
                return None
        if clean_scope:
            return None
        latest_id = idx.get("latest_sprint_id")
        return self.load_ledger(str(latest_id)) if latest_id else None

    def _adopt_continuation_ledger(
        self, ledger: Dict[str, Any], session_id: Optional[str], tab_id: Optional[Any], clean_scope: str
    ) -> Optional[Dict[str, Any]]:
        """Auto-adopt rotated chat_scope, tab_id, and session_id on non-terminal continuations."""
        safe_id, cur_scope = str(ledger.get("sprint_id") or ""), str(ledger.get("chat_scope") or "").strip()
        if ledger.get("status") in self.TERMINAL_SPRINT_STATUSES:
            return ledger if (not clean_scope or cur_scope == clean_scope) else None
        is_root = clean_scope in ("/app", "/app/") or (clean_scope.startswith("/u/") and clean_scope.rstrip("/").endswith("/app"))
        if clean_scope and clean_scope != cur_scope and not is_root:
            owner = self._find_ledger_by_chat_scope(clean_scope, self.load_active_index())
            if owner and owner.get("sprint_id") != safe_id and owner.get("status") not in self.TERMINAL_SPRINT_STATUSES:
                return None
        norm_sess = self.normalize_session_id(session_id, tab_id, default_session="")
        cli_only = norm_sess.startswith("cli:") and not clean_scope and tab_id is None
        changed = False
        if clean_scope and clean_scope != cur_scope:
            ledger["chat_scope"], changed = clean_scope, True
        if tab_id is not None and not isinstance(tab_id, bool) and ledger.get("tab_id") != tab_id:
            ledger["tab_id"], changed = tab_id, True
        if norm_sess and not (cli_only and ledger.get("session_id")) and ledger.get("session_id") != norm_sess:
            ledger["session_id"], changed = norm_sess, True
        if changed:
            self.save_ledger(ledger)
            active_idx = self.load_active_index()
            ptr = {
                "sprint_id": safe_id, "session_id": ledger.get("session_id") or "", "tab_id": ledger.get("tab_id"),
                "chat_scope": ledger.get("chat_scope") or "", "status": ledger.get("status") or "RUNNING", "updated_at": ledger["updated_at"],
            }
            if ptr["session_id"]:
                active_idx.setdefault("sessions", {})[ptr["session_id"]] = ptr
            if ptr["chat_scope"]:
                active_idx.setdefault("chat_scopes", {})[ptr["chat_scope"]] = ptr
            active_idx["latest_sprint_id"] = safe_id
            self.save_active_index(active_idx)
        return ledger

    def _capture_digests_map(self, rel_paths: Sequence[str]) -> Dict[str, Optional[str]]:
        return {rel: self.compute_file_sha256(rel) for rel in rel_paths}

    def _ensure_batch_baseline(
        self, batch: Dict[str, Any], force_reset: bool = False, mark_started: bool = True
    ) -> None:
        existing_base = batch.get("baseline_digests")
        if force_reset or not isinstance(existing_base, dict) or not existing_base:
            digests = self._capture_digests_map(batch.get("expected_files") or [])
            batch["baseline_digests"] = digests
            batch["current_digests"] = dict(digests)
            if force_reset and batch.get("external_writes"):
                batch["external_writes"] = [
                    w
                    for w in batch["external_writes"]
                    if isinstance(w, dict)
                    and w.get("rel_path")
                    and w.get("sha256") != digests.get(str(w.get("rel_path")))
                ]
        else:
            for rel in batch.get("expected_files") or []:
                if rel not in existing_base:
                    existing_base[rel] = self.compute_file_sha256(rel)
            batch["current_digests"] = self._capture_digests_map(batch.get("expected_files") or [])
        if mark_started and not batch.get("started_at"):
            batch["started_at"] = self.utc_now_iso()

    @staticmethod
    def _scopes_compatible(ledger_scope: Any, req_scope: str, allow_root_upgrade: bool = False) -> bool:
        ls, rs = str(ledger_scope or "").strip(), str(req_scope or "").strip()
        if not rs or ls == rs:
            return True
        is_root = ls in ("/app", "/app/") or (ls.startswith("/u/") and ls.rstrip("/").endswith("/app"))
        return bool(allow_root_upgrade and (not ls or is_root))

    def _find_ledger_by_chat_scope(
        self, clean_scope: str, idx: Mapping[str, Any]
    ) -> Optional[Dict[str, Any]]:
        scopes = idx.get("chat_scopes") if isinstance(idx.get("chat_scopes"), dict) else {}
        sc_rec = scopes.get(clean_scope)
        pref_id = str((sc_rec.get("sprint_id") if isinstance(sc_rec, dict) else sc_rec) or "").strip()
        matches: List[Dict[str, Any]] = []
        seen_ids = set()
        if pref_id:
            pref = self.load_ledger(pref_id)
            if pref is not None and str(pref.get("chat_scope") or "").strip() == clean_scope:
                matches.append(pref)
                seen_ids.add(str(pref.get("sprint_id") or pref_id))
        sprints_dir = self.paths.sprints_dir
        if sprints_dir.is_dir():
            for p in sorted(sprints_dir.glob("*.json")):
                if p.stem not in seen_ids:
                    cand = self.load_ledger(p.stem)
                    if cand is not None and str(cand.get("chat_scope") or "").strip() == clean_scope:
                        matches.append(cand)
        if not matches:
            return None
        return max(
            matches,
            key=lambda lg: (
                lg.get("status") not in self.TERMINAL_SPRINT_STATUSES,
                str(lg.get("sprint_id") or "") == pref_id,
                float(lg.get("updated_epoch") or lg.get("started_at_epoch") or 0.0),
            ),
        )

    def register_or_update_sprint(
        self, manifest: Mapping[str, Any], session_id: Optional[str] = None, tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None, manifest_turn_number: Optional[int] = None, status: str = "RUNNING",
    ) -> Dict[str, Any]:
        """Create or update a sprint ledger, supersede parents, and sync index."""
        safe_id = self.sanitize_sprint_id(manifest.get("sprint_id"))
        if not safe_id:
            raise ValueError(f"Invalid sprint_id: {manifest.get('sprint_id')!r}")
        norm_sess, clean_scope = self.normalize_session_id(session_id, tab_id), str(chat_scope or "").strip()
        now_iso, now_epoch, prior = self.utc_now_iso(), round(time.time(), 3), self.load_ledger(safe_id)
        raw_kind = manifest.get("kind") if "kind" in manifest else (prior.get("kind") if prior else None)
        kind = SprintArchetypeValidator.normalize_kind(raw_kind)[0] or SprintArchetypeValidator.DEFAULT_KIND
        raw_auto = manifest.get("autonomy_mode") if "autonomy_mode" in manifest else (prior.get("autonomy_mode") if prior else None)
        autonomy = SprintArchetypeValidator.normalize_autonomy_mode(raw_auto, "yolo", kind=kind)[0] or ("manual" if kind == "design" else "yolo")
        raw_hk = manifest.get("post_batch_hook") if "post_batch_hook" in manifest else (prior.get("post_batch_hook") if prior else None)
        top_hook, hk_err = SprintArchetypeValidator.normalize_post_batch_hook(raw_hk)
        eff_top_hook = top_hook if (hk_err is None and top_hook) else None
        raw_do = manifest.get("data_only") if "data_only" in manifest else (prior.get("data_only") if prior else None)
        data_only = (kind == "corpus") if not isinstance(raw_do, bool) else raw_do
        prior_by_id = {str(b["id"]): b for b in ((prior.get("batches") if prior else None) or []) if isinstance(b, dict) and b.get("id")}
        raw_batches = manifest.get("batches")
        if isinstance(raw_batches, list):
            batches = [
                self._normalize_batch_entry(
                    rb, idx, existing=prior_by_id.get(str(rb.get("id") or str(idx + 1)).strip()),
                    default_run_tests=(kind != "corpus"), default_hook=eff_top_hook,
                )
                for idx, rb in enumerate(raw_batches) if isinstance(rb, Mapping)
            ]
        else:
            batches = copy.deepcopy(prior["batches"]) if prior and isinstance(prior.get("batches"), list) else []
        cur_idx = max(0, min(int(manifest.get("current_batch_index", prior.get("current_batch_index", 0) if prior else 0) or 0), max(0, len(batches))))
        if 0 <= cur_idx < len(batches) and batches[cur_idx]["status"] == "PENDING":
            batches[cur_idx]["status"] = "IN_PROGRESS"
        for b_idx, batch_item in enumerate(batches):
            self._ensure_batch_baseline(batch_item, force_reset=False, mark_started=(b_idx == cur_idx or batch_item.get("status") == "IN_PROGRESS"))
        active_idx = self.load_active_index()
        superseded_ids = SprintLedgerSuperseder.supersede_for_registration(self, manifest, safe_id, norm_sess, clean_scope, active_idx, now_iso)
        p_turn = int(manifest_turn_number) if manifest_turn_number is not None else (prior.get("manifest_turn_number") if prior else None)
        ctx_raw = manifest.get("context_files") if "context_files" in manifest else (prior.get("context_files") if prior else [])
        man_act = manifest.get("manual_actions") if "manual_actions" in manifest else (prior.get("manual_actions") if prior else [])
        disp_title = str(manifest.get("title") or manifest.get("name") or (prior.get("title") if prior else "") or safe_id)
        ledger: Dict[str, Any] = {
            "schema_version": self.SCHEMA_VERSION, "sprint_id": safe_id, "name": str(manifest.get("name") or disp_title), "title": disp_title,
            "kind": kind, "autonomy_mode": autonomy, "data_only": data_only,
            "status": str(status or (prior.get("status") if prior else "RUNNING")).upper(),
            "session_id": norm_sess, "tab_id": tab_id if tab_id is not None else (prior.get("tab_id") if prior else None),
            "chat_scope": clean_scope or (prior.get("chat_scope") if prior else ""), "manifest_turn_number": p_turn,
            "target_projects": list(manifest.get("target_projects") or (prior.get("target_projects") if prior else []) or []),
            "context_files": self._normalize_rel_list(ctx_raw), "manual_actions": list(man_act or []),
            "current_batch_index": cur_idx, "batches": batches,
            "superseded_sprint_ids": sorted(set((prior.get("superseded_sprint_ids") if prior else []) or []) | set(superseded_ids)),
            "created_at": prior.get("created_at") if prior else now_iso,
            "started_at_epoch": prior.get("started_at_epoch") if prior else now_epoch,
            "updated_at": now_iso, "updated_epoch": now_epoch,
        }
        if eff_top_hook:
            ledger["post_batch_hook"] = eff_top_hook
        self.save_ledger(ledger)
        ptr = {"sprint_id": safe_id, "session_id": norm_sess, "tab_id": ledger["tab_id"], "chat_scope": ledger["chat_scope"], "status": ledger["status"], "updated_at": now_iso}
        active_idx.setdefault("sessions", {})[norm_sess] = ptr
        if ledger["chat_scope"]:
            active_idx.setdefault("chat_scopes", {})[ledger["chat_scope"]] = ptr
        active_idx["latest_sprint_id"] = safe_id
        self.save_active_index(active_idx)
        return ledger

    def capture_batch_baseline(
        self,
        sprint_id: str,
        batch_index: Optional[int] = None,
        force_reset: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Snapshot pre-batch SHA-256 baseline digests for the active or specified batch."""
        ledger = self.load_ledger(sprint_id)
        if ledger is None:
            return None
        batches = ledger.get("batches") or []
        idx = int(ledger.get("current_batch_index", 0) if batch_index is None else batch_index)
        if 0 <= idx < len(batches):
            if batches[idx]["status"] == "PENDING":
                batches[idx]["status"] = "IN_PROGRESS"
            self._ensure_batch_baseline(batches[idx], force_reset=force_reset)
            self.save_ledger(ledger)
        return ledger

    def apply_sprint_update(
        self, sprint_id: str, update_payload: Mapping[str, Any], chat_scope: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Apply an idempotent dynamic [SPRINT_UPDATE] directive to tasks/data/sprints/<sprint_id>.json."""
        from .SprintUpdateMerger import SprintUpdateMerger

        ledger, clean_scope = self.load_ledger(sprint_id), str(chat_scope or "").strip()
        upd_sid = str(update_payload.get("sprint_id") or update_payload.get("sprintId") or "").strip()
        if (
            ledger is None or (upd_sid and self.sanitize_sprint_id(upd_sid) != ledger.get("sprint_id"))
            or (clean_scope and not self._scopes_compatible(ledger.get("chat_scope", ""), clean_scope, True))
        ):
            return None
        def_rt = ledger.get("kind") != "corpus"
        top_hk, th_err = SprintArchetypeValidator.normalize_post_batch_hook(ledger.get("post_batch_hook"))
        eff_top = top_hk if (th_err is None and top_hk) else None
        enriched, hooks_by_low = dict(update_payload), {}
        for list_key in ("batches", "insert_batches"):
            if isinstance(update_payload.get(list_key), list):
                copied_list = []
                for raw_b in update_payload[list_key]:
                    if isinstance(raw_b, Mapping):
                        bc = dict(raw_b)
                        bc.setdefault("run_tests", def_rt)
                        bh, bh_err = SprintArchetypeValidator.normalize_post_batch_hook(bc.get("post_batch_hook"))
                        eff_bh = bh if (bh_err is None and bh) else eff_top
                        if eff_bh and bc.get("id"):
                            hooks_by_low[str(bc["id"]).strip().lower()] = eff_bh
                        copied_list.append(bc)
                    else:
                        copied_list.append(raw_b)
                enriched[list_key] = copied_list
        if isinstance(update_payload.get("current_batch"), Mapping):
            cb = update_payload["current_batch"]
            ch, ch_err = SprintArchetypeValidator.normalize_post_batch_hook(cb.get("post_batch_hook"))
            if ch_err is None and ch and cb.get("id"):
                hooks_by_low[str(cb["id"]).strip().lower()] = ch
        SprintUpdateMerger.apply_to_ledger(self, ledger, enriched)
        for batch_row in ledger.get("batches") or []:
            low_id = str(batch_row.get("id") or "").strip().lower()
            if low_id in hooks_by_low:
                batch_row["post_batch_hook"] = hooks_by_low[low_id]
            elif eff_top and not batch_row.get("post_batch_hook"):
                batch_row["post_batch_hook"] = eff_top
        self.save_ledger(ledger)
        return ledger

    def record_external_writes(
        self, written_rels: Sequence[str], source_label: str = "cli-hodo",
        session_id: Optional[str] = None,
        sprint_manifests: Optional[Sequence[Mapping[str, Any]]] = None,
        sprint_updates: Optional[Sequence[Mapping[str, Any]]] = None,
        sprint_id: Optional[str] = None, tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Record CLI hodo / hodo -Q / bridge writes and manifests onto the matching sprint ledger."""
        clean_scope = str(chat_scope or "").strip()
        req_sid = self.sanitize_sprint_id(sprint_id) if (sprint_id and str(sprint_id).strip()) else None
        if sprint_id and str(sprint_id).strip() and req_sid is None:
            return None
        for upd in sprint_updates or ():
            if isinstance(upd, Mapping):
                u_sid = str(upd.get("sprint_id") or upd.get("sprintId") or "").strip()
                if u_sid and req_sid and self.sanitize_sprint_id(u_sid) != req_sid:
                    return None
        for mf in sprint_manifests or ():
            if isinstance(mf, Mapping) and mf.get("sprint_id"):
                self.register_or_update_sprint(
                    mf, session_id=session_id or f"cli:{source_label}", tab_id=tab_id, chat_scope=clean_scope or None
                )
        ledger = self.resolve_active_ledger(sprint_id=sprint_id, session_id=session_id, tab_id=tab_id, chat_scope=clean_scope or None)
        if ledger is None or ledger.get("status") in self.TERMINAL_SPRINT_STATUSES:
            return None if sprint_updates else ledger
        if sprint_updates:
            if clean_scope and not self._scopes_compatible(ledger.get("chat_scope", ""), clean_scope, bool(req_sid)):
                return None
            for upd in sprint_updates:
                if isinstance(upd, Mapping):
                    updated = self.apply_sprint_update(ledger["sprint_id"], upd, chat_scope=clean_scope or None)
                    if updated is None:
                        return None
                    ledger = updated
        norm_written, batches_list = self._normalize_rel_list(written_rels), ledger.get("batches") or []
        if not norm_written or not batches_list:
            return ledger
        cur_idx = max(0, min(int(ledger.get("current_batch_index") or 0), len(batches_list)))
        now_iso, mutated = self.utc_now_iso(), False
        for rel in norm_written:
            chosen_idx = next(
                (i for i in range(cur_idx, len(batches_list))
                 if batches_list[i].get("status") not in ("DONE", "SKIPPED")
                 and rel in (batches_list[i].get("expected_files") or [])),
                next((i for i, b in enumerate(batches_list) if rel in (b.get("expected_files") or [])), None),
            )
            if chosen_idx is None:
                continue
            target_b, sha = batches_list[chosen_idx], self.compute_file_sha256(rel)
            cur_digests = dict(target_b.get("current_digests") or {})
            cur_digests[rel] = sha
            ext_writes = list(target_b.get("external_writes") or [])
            ext_writes.append({"rel_path": rel, "sha256": sha, "source": source_label, "written_at": now_iso})
            target_b["current_digests"], target_b["external_writes"] = cur_digests, ext_writes[-50:]
            mutated = True
        if mutated:
            self.save_ledger(ledger)
        return ledger

    def _evaluate_batch_disk_progress(self, batch: Dict[str, Any]) -> Dict[str, Any]:
        expected: List[str] = list(batch.get("expected_files") or [])
        baseline: Dict[str, Optional[str]] = dict(batch.get("baseline_digests") or {})
        recorded_rels = {
            str(w.get("rel_path"))
            for w in (batch.get("external_writes") or [])
            if isinstance(w, dict) and w.get("rel_path")
        }

        live_digests: Dict[str, Optional[str]] = {}
        verified_files: List[str] = []
        missing_files: List[str] = []
        unchanged_existing_files: List[str] = []

        for rel in expected:
            cur_sha = self.compute_file_sha256(rel)
            live_digests[rel] = cur_sha
            if cur_sha is None:
                missing_files.append(rel)
                continue
            has_base_key = rel in baseline
            base_sha = baseline.get(rel)
            if not has_base_key:
                if rel in recorded_rels:
                    verified_files.append(rel)
                else:
                    unchanged_existing_files.append(rel)
            elif base_sha is None or cur_sha != base_sha or rel in recorded_rels:
                verified_files.append(rel)
            else:
                unchanged_existing_files.append(rel)

        batch["current_digests"] = live_digests
        all_satisfied = bool(expected) and len(verified_files) == len(expected)
        return {
            "batch_id": batch.get("id"),
            "expected_files": expected,
            "verified_files": verified_files,
            "missing_files": missing_files,
            "unchanged_existing_files": unchanged_existing_files,
            "live_digests": live_digests,
            "all_files_satisfied": all_satisfied,
        }

    @staticmethod
    def _can_fast_forward_future_batch(
        batch: Mapping[str, Any], eval_res: Mapping[str, Any], claimed_rels: Sequence[str]
    ) -> bool:
        expected = list(batch.get("expected_files") or [])
        if not expected or not eval_res.get("all_files_satisfied"):
            return False
        baseline = batch.get("baseline_digests")
        base_map = baseline if isinstance(baseline, Mapping) else {}
        recorded_rels = {
            str(w.get("rel_path"))
            for w in (batch.get("external_writes") or [])
            if isinstance(w, Mapping) and w.get("rel_path")
        }
        claimed_set = set(claimed_rels)
        live_digests = eval_res.get("live_digests") or {}
        for rel in expected:
            cur_sha = live_digests.get(rel)
            if cur_sha is None:
                return False
            if rel in claimed_set and rel not in recorded_rels:
                return False
            changed = (rel in base_map) and (cur_sha != base_map.get(rel))
            if not (changed or rel in recorded_rels):
                return False
        return True

    def _reconcile_without_ledger(
        self,
        sprint_id: Optional[str],
        started_at_epoch: float,
        expected_files: Optional[Sequence[str]],
        pending_parts: List[Dict[str, Any]],
        part_receipts: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        norm_expected = self._normalize_rel_list(expected_files)
        rows, verified, missing = self._collect_reconcile_files(
            norm_expected, set(), False, True, started_at_epoch
        )
        return {
            "ok": True, "has_ledger": False, "sprint_id": str(sprint_id or ""),
            "started_at_epoch": started_at_epoch, "files": rows,
            "verified_files": verified, "missing_files": missing,
            "all_expected_verified": bool(norm_expected) and not missing,
            "skip_reprompt_run_tests": False, "fast_forwarded_batches": [],
            "pending_parts": pending_parts, "assembled_part_receipts": part_receipts,
        }

    def _collect_reconcile_files(
        self,
        target_expected: Sequence[str],
        verified_set: set,
        all_done: bool,
        use_epoch_check: bool,
        started_at_epoch: float,
    ) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
        rows, verified_out, missing_out = [], [], []
        for rel in target_expected:
            target_p, err = self.paths.resolve_safe_file_target(rel)
            exists = bool(err is None and target_p is not None and target_p.is_file())
            mtime = round(target_p.stat().st_mtime, 3) if exists and target_p else None
            sha = self.compute_file_sha256(rel) if exists else None
            is_ver = rel in verified_set or (all_done and exists)
            if not is_ver and use_epoch_check and exists:
                if started_at_epoch <= 0.0 and not verified_set and not all_done:
                    is_ver = not hasattr(self, "_active_ledger_reconcile_flag")
                elif started_at_epoch > 0.0 and mtime is not None and mtime >= started_at_epoch - 1.0:
                    is_ver = True
            (verified_out if is_ver else missing_out).append(rel)
            rows.append(
                {
                    "rel_path": rel, "exists": exists, "mtime": mtime,
                    "sha256": sha, "sha256_12": sha[:12] if sha else None, "verified": is_ver,
                }
            )
        return rows, verified_out, missing_out

    def _fast_forward_satisfied_batches(
        self, ledger: Dict[str, Any]
    ) -> Tuple[int, int, List[str], bool]:
        batches: List[Dict[str, Any]] = ledger.get("batches") or []
        def_rt = ledger.get("kind") != "corpus"
        orig_idx = max(0, min(int(ledger.get("current_batch_index") or 0), len(batches)))
        cur_idx = orig_idx
        while cur_idx < len(batches) and batches[cur_idx].get("status") in ("DONE", "SKIPPED"):
            cur_idx += 1
        satisfied_indices, claimed_rels, probe_idx = [], [], cur_idx
        while probe_idx < len(batches):
            b_entry = batches[probe_idx]
            if b_entry.get("status") in ("DONE", "SKIPPED"):
                probe_idx += 1
                continue
            eval_res = self._evaluate_batch_disk_progress(b_entry)
            if probe_idx == cur_idx and not eval_res["all_files_satisfied"]:
                break
            if probe_idx != cur_idx and not self._can_fast_forward_future_batch(b_entry, eval_res, claimed_rels):
                break
            satisfied_indices.append(probe_idx)
            for rel_c in b_entry.get("expected_files") or []:
                if rel_c not in claimed_rels:
                    claimed_rels.append(rel_c)
            probe_idx += 1
        fast_forwarded, skip_reprompt = [], False
        if satisfied_indices:
            for done_i in satisfied_indices[:-1]:
                if batches[done_i].get("status") not in ("DONE", "SKIPPED"):
                    batches[done_i]["status"], batches[done_i]["completed_at"] = "DONE", self.utc_now_iso()
                    fast_forwarded.append(str(batches[done_i]["id"]))
            last_sat = satisfied_indices[-1]
            last_batch = batches[last_sat]
            if last_batch.get("run_tests", def_rt) and not last_batch.get("tests_passed"):
                cur_idx, last_batch["status"], skip_reprompt = last_sat, "READY_FOR_TESTS", True
            else:
                if last_batch.get("status") not in ("DONE", "SKIPPED"):
                    last_batch["status"], last_batch["completed_at"] = "DONE", self.utc_now_iso()
                    fast_forwarded.append(str(last_batch["id"]))
                cur_idx = last_sat + 1
        while cur_idx < len(batches) and batches[cur_idx].get("status") in ("DONE", "SKIPPED"):
            cur_idx += 1
        if cur_idx < len(batches):
            was_pending = batches[cur_idx].get("status") == "PENDING"
            if was_pending:
                batches[cur_idx]["status"] = "IN_PROGRESS"
            self._ensure_batch_baseline(batches[cur_idx], force_reset=bool(was_pending and cur_idx > orig_idx), mark_started=True)
        return cur_idx, orig_idx, fast_forwarded, skip_reprompt

    def reconcile(
        self,
        sprint_id: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        started_at_epoch: float = 0.0,
        expected_files: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Reconcile sprint ledger against live SHA-256 disk state, fast-forwarding completed batches."""
        stager = AtomicFileStager(self.paths)
        pending_parts, part_receipts = stager.inspect_pending_parts(), stager.load_assembled_receipts()
        ledger = self.resolve_active_ledger(sprint_id=sprint_id, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope)
        safe_req = self.sanitize_sprint_id(sprint_id) if sprint_id else None
        if ledger is None or (safe_req and ledger.get("sprint_id") != safe_req):
            return self._reconcile_without_ledger(sprint_id, started_at_epoch, expected_files, pending_parts, part_receipts)

        cur_idx, orig_idx, fast_forwarded, skip_reprompt = self._fast_forward_satisfied_batches(ledger)
        ledger["current_batch_index"] = cur_idx
        self.save_ledger(ledger)
        batches: List[Dict[str, Any]] = ledger.get("batches") or []
        target_expected = (
            self._normalize_rel_list(expected_files)
            if expected_files is not None
            else (batches[cur_idx]["expected_files"] if cur_idx < len(batches) else [])
        )
        active_eval = (
            self._evaluate_batch_disk_progress(batches[cur_idx])
            if cur_idx < len(batches)
            else {"verified_files": [], "missing_files": [], "unchanged_existing_files": [], "all_files_satisfied": True}
        )
        self._active_ledger_reconcile_flag = True
        try:
            rows_out, ver_out, miss_out = self._collect_reconcile_files(
                target_expected, set(active_eval["verified_files"]), cur_idx >= len(batches), expected_files is not None, started_at_epoch
            )
        finally:
            delattr(self, "_active_ledger_reconcile_flag")
        return {
            "ok": True, "has_ledger": True, "sprint_id": ledger["sprint_id"],
            "kind": ledger.get("kind", SprintArchetypeValidator.DEFAULT_KIND),
            "autonomy_mode": ledger.get("autonomy_mode", "yolo"),
            "data_only": bool(ledger.get("data_only", False)),
            "post_batch_hook": ledger.get("post_batch_hook"),
            "status": ledger.get("status", "RUNNING"), "session_id": ledger.get("session_id", ""),
            "current_batch_index": cur_idx, "previous_batch_index": orig_idx,
            "current_batch_id": batches[cur_idx]["id"] if cur_idx < len(batches) else None,
            "all_batches_complete": cur_idx >= len(batches),
            "skip_reprompt_run_tests": skip_reprompt, "fast_forwarded_batches": fast_forwarded,
            "files": rows_out, "verified_files": ver_out, "missing_files": miss_out,
            "unchanged_existing_files": active_eval.get("unchanged_existing_files", []),
            "all_expected_verified": bool(target_expected) and not miss_out,
            "pending_parts": pending_parts, "assembled_part_receipts": part_receipts, "ledger": ledger,
        }

    def _resolve_batch_index(
        self, batches: Sequence[Mapping[str, Any]], batch_selector: Any
    ) -> Optional[int]:
        if isinstance(batch_selector, int) and not isinstance(batch_selector, bool):
            return batch_selector if 0 <= batch_selector < len(batches) else None
        sel_str = str(batch_selector or "").strip()
        if not sel_str:
            return None
        for idx, b in enumerate(batches):
            if str(b.get("id") or "") == sel_str:
                return idx
        if sel_str.isdigit():
            idx_num = int(sel_str)
            if 0 <= idx_num < len(batches):
                return idx_num
        return None

    def mutate_batch(
        self, sprint_id: str, action: str, batch_selector: Any,
        session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Execute start_here, mark_done, or skip_batch on a batch row in the sprint ledger."""
        ledger = self.resolve_active_ledger(sprint_id=sprint_id, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope)
        if ledger is None:
            return None, f"Sprint ledger not found: {sprint_id!r}"
        batches: List[Dict[str, Any]] = ledger.get("batches") or []
        target_idx = self._resolve_batch_index(batches, batch_selector)
        if target_idx is None:
            return None, f"Batch {batch_selector!r} not found in sprint '{ledger['sprint_id']}'."
        act, now_iso = str(action or "").strip().lower(), self.utc_now_iso()
        if act == "start_here":
            for idx, b in enumerate(batches):
                if idx < target_idx:
                    if b.get("status") not in ("DONE", "SKIPPED"):
                        b["status"], b["completed_at"] = "SKIPPED", now_iso
                    self._ensure_batch_baseline(b, force_reset=False, mark_started=False)
                elif idx == target_idx:
                    b["status"], b["tests_passed"], b["completed_at"], b["external_writes"] = "IN_PROGRESS", False, None, []
                    self._ensure_batch_baseline(b, force_reset=True, mark_started=True)
                else:
                    prev_status = b.get("status")
                    if prev_status not in ("SKIPPED",):
                        b["status"], b["tests_passed"], b["completed_at"], b["started_at"], b["external_writes"] = "PENDING", False, None, None, []
                        if prev_status != "PENDING":
                            b["baseline_digests"] = {}
                    self._ensure_batch_baseline(b, force_reset=False, mark_started=False)
            ledger["current_batch_index"] = target_idx
            if ledger.get("status") in self.TERMINAL_SPRINT_STATUSES:
                ledger["status"] = "RUNNING"
        elif act in ("mark_done", "skip_batch"):
            batches[target_idx]["status"], batches[target_idx]["completed_at"] = ("DONE" if act == "mark_done" else "SKIPPED"), now_iso
            if act == "mark_done":
                batches[target_idx]["tests_passed"] = True
            if int(ledger.get("current_batch_index") or 0) <= target_idx:
                next_idx = target_idx + 1
                while next_idx < len(batches) and batches[next_idx].get("status") in ("DONE", "SKIPPED"):
                    next_idx += 1
                ledger["current_batch_index"] = next_idx
                if next_idx < len(batches):
                    batches[next_idx]["status"] = "IN_PROGRESS"
                    self._ensure_batch_baseline(batches[next_idx], force_reset=True)
        else:
            return None, f"Unsupported batch mutation {action!r}; expected start_here, mark_done, or skip_batch."
        if session_id:
            ledger["session_id"] = self.normalize_session_id(session_id, tab_id)
        self.save_ledger(ledger)
        return ledger, None

    def record_batch_test_result(
        self, sprint_id: str, passed: bool, batch_selector: Optional[Any] = None
    ) -> Optional[Dict[str, Any]]:
        """Mark test result on the current or specified batch and advance when passed."""
        ledger = self.load_ledger(sprint_id)
        if ledger is None:
            return None
        batches: List[Dict[str, Any]] = ledger.get("batches") or []
        idx = self._resolve_batch_index(batches, batch_selector) if batch_selector is not None else int(ledger.get("current_batch_index") or 0)
        if idx is None or not (0 <= idx < len(batches)):
            return ledger
        batches[idx]["tests_passed"] = bool(passed)
        if passed:
            batches[idx]["status"], batches[idx]["completed_at"] = "DONE", self.utc_now_iso()
            if int(ledger.get("current_batch_index") or 0) == idx:
                next_idx = idx + 1
                while next_idx < len(batches) and batches[next_idx].get("status") in ("DONE", "SKIPPED"):
                    next_idx += 1
                ledger["current_batch_index"] = next_idx
                if next_idx < len(batches):
                    batches[next_idx]["status"] = "IN_PROGRESS"
                    self._ensure_batch_baseline(batches[next_idx], force_reset=True)
        else:
            batches[idx]["status"] = "FAILED"
        self.save_ledger(ledger)
        return ledger

    def mark_completed(self, sprint_id: str) -> Optional[Dict[str, Any]]:
        """Mark a sprint ledger COMPLETED and synchronize active_sprint.json statuses."""
        ledger = self.load_ledger(sprint_id)
        if ledger is None:
            return None
        now_iso = self.utc_now_iso()
        ledger["status"] = "COMPLETED"
        ledger["completed_at"] = now_iso
        ledger["updated_at"] = now_iso
        ledger["current_batch_index"] = len(ledger.get("batches") or [])
        self.save_ledger(ledger)
        self.save_active_index(self.load_active_index())
        return ledger

    def supersede_sprint(
        self,
        sprint_id: str,
        by_sprint_id: str,
        reason: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Mark sprint_id SUPERSEDED by by_sprint_id and sync active_sprint.json."""
        return SprintLedgerSuperseder.supersede_sprint(
            self, sprint_id, by_sprint_id, reason=reason
        )
