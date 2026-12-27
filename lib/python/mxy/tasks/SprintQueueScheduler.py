"""80%-cap drain-to-completion lock-disjoint sprint queue scheduler."""

from __future__ import annotations

import datetime
import json
import math
from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.core import workspace  # AtomicFileWriter

from .BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
from .CaptureParser import CaptureParser
from .SprintStateLedger import SprintStateLedger
from .WorkspacePaths import WorkspacePaths


class SprintQueueScheduler:
    """Persists queued sprint seeds and admits lock-disjoint work under 80% 5h cap."""

    SCHEMA_VERSION = 1
    QUEUE_FILENAME = "sprint_queue.json"
    MAX_CURRENT_5H_ADMIT_PCT = 75.0
    MAX_PROJECTED_5H_PCT = 80.0
    DEFAULT_PCT_PER_BATCH = 2.0
    DEFAULT_SEED_BATCHES = 4
    DEFAULT_ACTIVE_TTL_SEC = 21600.0
    MAX_HISTORY_ITEMS = 25
    MV3_VENDOR_CONSUMERS = ("audio", "chatx")
    TERMINAL_STATUSES = frozenset({"COMPLETED", "SUPERSEDED", "STOPPED", "IDLE", "CANCELLED"})
    QUEUE_LEDGER_OPS = frozenset(
        {"queue_enqueue", "queue_list", "queue_admit", "queue_remove", "queue_clear"}
    )
    _QUEUE_LOCK = threading.RLock()

    CALIBRATION_FILENAME = "quota_calibration.json"
    TIER_DEFAULTS: Mapping[str, Tuple[str, str]] = {
        "frontier": ("4-carbon", "HIGH"),
        "standard": ("4-neon", "HIGH"),
        "mechanical": ("4-neon", "MED"),
        "fast": ("4-hydrogen", "LOW"),
    }
    GEAR_TO_TIER: Mapping[str, str] = {
        "XHIGH": "frontier",
        "HIGH": "standard",
        "MED": "mechanical",
        "LOW": "fast",
        "NONE": "fast",
    }
    VALID_GEARS = frozenset({"XHIGH", "HIGH", "MED", "LOW"})

    def __init__(
        self, paths: WorkspacePaths, ledger_store: Optional[SprintStateLedger] = None,
        queue_path: Optional[Path] = None, pct_per_batch: float = DEFAULT_PCT_PER_BATCH,
        active_ttl_sec: float = DEFAULT_ACTIVE_TTL_SEC, clock_fn: Callable[[], float] = time.time,
        calibration_path: Optional[Path | str] = None
    ) -> None:
        """Bind WorkspacePaths, SprintStateLedger, calibration path, and clock."""
        self.paths: WorkspacePaths = paths.with_scope(None)
        self.ledger_store: SprintStateLedger = ledger_store or SprintStateLedger(self.paths)
        self._queue_path: Path = (
            Path(queue_path).expanduser().resolve()
            if queue_path is not None
            else self.paths.projects_root / "tasks" / "data" / self.QUEUE_FILENAME
        )
        self._calibration_path: Path = (
            Path(calibration_path).expanduser().resolve()
            if calibration_path is not None
            else self.paths.projects_root / "qs" / "data" / self.CALIBRATION_FILENAME
        )
        self.pct_per_batch: float = max(0.1, float(pct_per_batch))
        self.active_ttl_sec: float = max(60.0, float(active_ttl_sec))
        self.clock_fn: Callable[[], float] = clock_fn

    def calibrationPath(self) -> Path:
        """Return configured gitignored qs/data/quota_calibration.json path."""
        return self._calibration_path

    def loadCalibration(self) -> Optional[Dict[str, Any]]:
        """Load optional quota_calibration.json burn table, or None when absent."""
        if not self._calibration_path.is_file():
            return None
        try:
            raw = json.loads(self._calibration_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        if not isinstance(raw, dict):
            return None
        has_slug = isinstance(raw.get("by_slug_gear"), Mapping)
        has_tiers = isinstance(raw.get("tiers"), Mapping)
        return raw if (has_slug or has_tiers) else None

    def queuePath(self) -> Path:
        """Return canonical gitignored JSON path tasks/data/sprint_queue.json."""
        return self._queue_path

    def _utcNowIso(self) -> str:
        """Format current clock_fn epoch as UTC YYYY-MM-DDTHH:MM:SSZ."""
        dt = datetime.datetime.fromtimestamp(self.clock_fn(), tz=datetime.timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _loadUnsafe(self) -> Dict[str, Any]:
        """Load persisted sprint queue payload inside _QUEUE_LOCK."""
        if self._queue_path.is_file():
            try:
                raw = json.loads(self._queue_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                    raw.setdefault("schema_version", self.SCHEMA_VERSION)
                    raw.setdefault("seq", len(raw["items"]))
                    raw.setdefault("history", [])
                    return raw
            except (OSError, ValueError):
                pass
        return {
            "schema_version": self.SCHEMA_VERSION,
            "updated_at": self._utcNowIso(),
            "seq": 0,
            "items": [],
            "history": [],
        }

    def _saveUnsafe(self, state: Dict[str, Any]) -> None:
        """Persist sprint queue dictionary atomically inside _QUEUE_LOCK."""
        state["schema_version"] = self.SCHEMA_VERSION
        state["updated_at"] = self._utcNowIso()
        workspace.AtomicFileWriter.writeJsonAtomic(self._queue_path, state)

    @classmethod
    def expandLockScopes(
        cls, target_projects: Sequence[str], expected_files: Sequence[str] = ()
    ) -> List[str]:
        """Expand target_projects and file prefixes into project lock scopes."""
        scopes: Set[str] = set()
        for raw in target_projects or ():
            slug = str(raw or "").strip().lower()
            if slug:
                scopes.add(slug)
        for rel in expected_files or ():
            clean = str(rel or "").strip().lstrip("./")
            if "/" in clean:
                head = clean.split("/", 1)[0].strip().lower()
                if head and head != "config":
                    scopes.add(head)
        if "core" in scopes:
            scopes.update(cls.MV3_VENDOR_CONSUMERS)
        return sorted(scopes)

    @classmethod
    def _resolveSlugGear(
        cls, spec: Mapping[str, Any], parent: Optional[Mapping[str, Any]] = None,
        ignore_gear: bool = False
    ) -> Tuple[str, str, str]:
        """Resolve canonical (picker_slug, gear, tier) with 4-neon defaults."""
        p_map = parent if isinstance(parent, Mapping) else {}
        raw_mod = str(
            spec.get("model") or spec.get("model_slug") or spec.get("picker_slug")
            or p_map.get("model") or p_map.get("model_slug") or p_map.get("picker_slug") or ""
        ).strip().lower()
        raw_tier = str(spec.get("tier") or "").strip().lower()
        p_tier = str(p_map.get("tier") or "").strip().lower()
        raw_gear = "" if ignore_gear else str(spec.get("gear") or "").strip().upper()
        sp_kind = str(spec.get("kind") or p_map.get("kind") or "").strip().lower()
        if sp_kind not in ("impl", "design", "audit", "corpus"):
            sp_kind = "corpus" if bool(spec.get("data_only") or p_map.get("data_only")) else "impl"
        if raw_tier in cls.TIER_DEFAULTS:
            tier = raw_tier
        elif not raw_mod and p_tier == "frontier" and raw_gear in ("", "HIGH", "XHIGH"):
            tier = "frontier"
        elif raw_gear in cls.GEAR_TO_TIER:
            tier = cls.GEAR_TO_TIER[raw_gear]
        elif p_tier in cls.TIER_DEFAULTS and (p_tier != "standard" or sp_kind in ("design", "audit")):
            tier = p_tier
        else:
            tier = "standard" if sp_kind in ("design", "audit") else "mechanical"
        def_slug, def_gear = cls.TIER_DEFAULTS[tier]
        slug = def_slug
        for tok, cand_slug in (("carbon", "4-carbon"), ("neon", "4-neon"), ("hydrogen", "4-hydrogen")):
            if tok in raw_mod:
                slug = cand_slug
                break
        gear = raw_gear if raw_gear in cls.VALID_GEARS else ("LOW" if raw_gear == "NONE" else def_gear)
        return slug, gear, tier

    @classmethod
    def _lookupBurnPct(
        cls, slug: str, gear: str, tier: str, calibration: Optional[Mapping[str, Any]],
        fallback_rate: float
    ) -> float:
        """Look up usage_pct_per_batch in by_slug_gear/tiers or fallback_rate."""
        if not isinstance(calibration, Mapping):
            return fallback_rate
        by_sg = calibration.get("by_slug_gear")
        cell: Any = None
        if isinstance(by_sg, Mapping):
            key = f"{slug}:{gear}"
            cell = by_sg.get(key)
            if cell is None:
                cell = next((v for k, v in by_sg.items() if str(k).lower() == key.lower()), None)
        if cell is None and isinstance(calibration.get("tiers"), Mapping):
            t_cell = calibration["tiers"].get(tier)
            if isinstance(t_cell, Mapping):
                c_slug = str(t_cell.get("picker_slug") or slug).lower()
                c_gear = str(t_cell.get("gear") or gear).upper()
                if c_slug == slug and c_gear == gear:
                    cell = t_cell
            elif not isinstance(by_sg, Mapping):
                cell = t_cell
        raw_val = cell.get("usage_pct_per_batch", cell.get("pct_per_batch")) if isinstance(cell, Mapping) else cell
        if raw_val is None or isinstance(raw_val, bool):
            return fallback_rate
        try:
            pct = float(raw_val)
        except (TypeError, ValueError):
            return fallback_rate
        return pct if (math.isfinite(pct) and pct > 0.0) else fallback_rate

    @classmethod
    def estimatePayloadCost(
        cls,
        kind: str,
        payload: Mapping[str, Any],
        pct_per_batch: float = DEFAULT_PCT_PER_BATCH,
        explicit_batches: Optional[int] = None,
        explicit_pct: Optional[float] = None,
        calibration: Optional[Mapping[str, Any]] = None,
    ) -> Tuple[int, float]:
        """Compute (estimated_batches, estimated_5h_pct) using calibration or rate."""
        rate = max(0.1, float(pct_per_batch))
        raw_batches = payload.get("batches")
        has_batches = isinstance(raw_batches, list) and len(raw_batches) > 0
        if explicit_batches is not None and int(explicit_batches) >= 1:
            est_batches = int(explicit_batches)
        elif kind == "manifest" and has_batches:
            est_batches = len(raw_batches)
        elif isinstance(payload.get("estimated_batches"), int) and payload["estimated_batches"] >= 1:
            est_batches = int(payload["estimated_batches"])
        else:
            est_batches = cls.DEFAULT_SEED_BATCHES
        raw_pct = explicit_pct if explicit_pct is not None else payload.get("estimated_5h_pct")
        if raw_pct is not None:
            return est_batches, max(0.1, round(float(raw_pct), 3))
        if not isinstance(calibration, Mapping):
            return est_batches, round(est_batches * rate, 3)
        if has_batches:
            burns = [
                cls._lookupBurnPct(*cls._resolveSlugGear(b, payload), calibration, rate)
                for b in raw_batches
                if isinstance(b, Mapping)
            ]
            if burns:
                total = sum(burns) if explicit_batches is None else (sum(burns) / len(burns)) * est_batches
                return est_batches, max(0.1, round(total, 3))
        ignore_gear = bool(payload.get("_seed_gear_synthesized"))
        slug, gear, tier = cls._resolveSlugGear(payload, None, ignore_gear=ignore_gear)
        unit = cls._lookupBurnPct(slug, gear, tier, calibration, rate)
        return est_batches, max(0.1, round(est_batches * unit, 3))

    def _parseCandidateInput(
        self, payload: Optional[Mapping[str, Any]], raw_text: Optional[str]
    ) -> Tuple[str, Dict[str, Any]]:
        """Validate a seed or manifest dict/text via CaptureParser."""
        parser = CaptureParser(self.paths)
        text = str(raw_text or "").strip()
        if not text:
            if not isinstance(payload, Mapping):
                raise ValueError("Sprint queue item requires 'payload' object or 'raw_text'.")
            text = json.dumps(dict(payload), ensure_ascii=False)
        kind, validated, err = parser.parse_sprint_launch_text(text)
        if err is not None or kind is None or validated is None:
            raise ValueError(err or "Invalid sprint seed or manifest payload.")
        return kind, validated

    @staticmethod
    def _extractRawMap(
        payload: Optional[Mapping[str, Any]], raw_text: Optional[str]
    ) -> Dict[str, Any]:
        """Extract un-defaulted input mapping from payload or raw_text JSON."""
        if isinstance(payload, Mapping):
            return dict(payload)
        txt = str(raw_text or "").strip()
        if "[SPRINT]" in txt and "[/SPRINT]" in txt:
            txt = txt.split("[SPRINT]", 1)[1].rsplit("[/SPRINT]", 1)[0].strip()
        try:
            parsed = json.loads(txt)
            return dict(parsed) if isinstance(parsed, Mapping) else {}
        except (ValueError, TypeError):
            return {}

    @classmethod
    def _buildCostSpec(
        cls, kind: str, validated: Mapping[str, Any], raw_in: Mapping[str, Any]
    ) -> Dict[str, Any]:
        """Merge validated batches with raw explicit routing hints for costing."""
        merged = dict(validated)
        for key in ("estimated_batches", "estimated_5h_pct", "tier", "model", "kind", "data_only"):
            if key in raw_in and raw_in[key] is not None:
                merged[key] = raw_in[key]
        if kind == "seed" and "gear" not in raw_in:
            merged["_seed_gear_synthesized"] = True
        elif kind == "manifest" and isinstance(raw_in.get("batches"), list) and isinstance(validated.get("batches"), list):
            raw_b = raw_in["batches"]
            merged["batches"] = [
                {**dict(vb), **({"gear": ""} if isinstance(rb, Mapping) and "gear" not in rb else {})}
                for vb, rb in zip(validated["batches"], raw_b)
                if isinstance(vb, Mapping)
            ]
        return merged

    def enqueue(
        self,
        payload: Optional[Mapping[str, Any]] = None,
        raw_text: Optional[str] = None,
        estimated_batches: Optional[int] = None,
        estimated_5h_pct: Optional[float] = None,
        source_label: str = "cli",
    ) -> Dict[str, Any]:
        """Validate and persist a queued sprint seed or manifest in FIFO order."""
        raw_in = self._extractRawMap(payload, raw_text)
        kind, validated = self._parseCandidateInput(payload, raw_text)
        sid = str(validated["sprint_id"])
        batch_files = [
            str(f)
            for b in (validated.get("batches") or [])
            if isinstance(b, Mapping)
            for f in (b.get("expected_files") or [])
        ]
        has_exp_pct = estimated_5h_pct is not None or raw_in.get("estimated_5h_pct") is not None
        has_exp_bat = estimated_batches is not None or isinstance(raw_in.get("estimated_batches"), int)
        cost_spec = self._buildCostSpec(kind, validated, raw_in)
        est_batches, est_pct = self.estimatePayloadCost(
            kind, cost_spec, pct_per_batch=self.pct_per_batch,
            explicit_batches=estimated_batches, explicit_pct=estimated_5h_pct,
            calibration=self.loadCalibration(),
        )
        locks = self.expandLockScopes(validated.get("target_projects") or [], batch_files)
        now_iso = self._utcNowIso()
        with self._QUEUE_LOCK:
            state = self._loadUnsafe()
            items: List[Dict[str, Any]] = list(state.get("items") or [])
            idx = next((i for i, it in enumerate(items) if str(it.get("sprint_id") or "").lower() == sid.lower()), None)
            if idx is not None:
                qid = str(items[idx].get("queue_id") or f"q_{sid}")
                enqueued_at = str(items[idx].get("enqueued_at") or now_iso)
            else:
                state["seq"] = int(state.get("seq") or 0) + 1
                qid, enqueued_at = f"q{int(state['seq']):04d}_{sid}", now_iso
            entry: Dict[str, Any] = {
                "queue_id": qid, "sprint_id": sid, "title": str(validated.get("title") or sid),
                "kind": kind, "target_projects": list(validated.get("target_projects") or []),
                "lock_scopes": locks, "estimated_batches": est_batches, "estimated_5h_pct": est_pct,
                "explicit_batches": has_exp_bat, "explicit_5h_pct": has_exp_pct,
                "seed_gear_synthesized": bool(cost_spec.get("_seed_gear_synthesized")),
                "status": "QUEUED", "source_label": str(source_label or "cli"),
                "enqueued_at": enqueued_at, "updated_at": now_iso, "payload": validated,
            }
            if idx is not None:
                items[idx] = entry
            else:
                items.append(entry)
            state["items"] = items
            self._saveUnsafe(state)
        return entry

    def remove(self, selector: str) -> Optional[Dict[str, Any]]:
        """Remove a queued sprint matching sprint_id or queue_id; return entry."""
        key = str(selector or "").strip().lower()
        if not key:
            return None
        with self._QUEUE_LOCK:
            state = self._loadUnsafe()
            items = list(state.get("items") or [])
            hit_idx = next(
                (
                    i
                    for i, it in enumerate(items)
                    if key in {str(it.get("sprint_id") or "").lower(), str(it.get("queue_id") or "").lower()}
                ),
                None,
            )
            if hit_idx is None:
                return None
            removed = items.pop(hit_idx)
            state["items"] = items
            self._saveUnsafe(state)
            return removed

    def clear(self, include_history: bool = False) -> int:
        """Clear all pending queued sprint items and return cleared count."""
        with self._QUEUE_LOCK:
            state = self._loadUnsafe()
            count = len(state.get("items") or [])
            state["items"] = []
            if include_history:
                state["history"] = []
            self._saveUnsafe(state)
            return count

    def collectInflightState(
        self,
        pct_per_batch: Optional[float] = None,
        calibration: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Inspect non-terminal SprintStateLedger runs for locks and 5h burn."""
        rate = max(0.1, float(pct_per_batch if pct_per_batch is not None else self.pct_per_batch))
        calib = calibration if pct_per_batch is None else None
        if calib is None and pct_per_batch is None:
            calib = self.loadCalibration()
        sprints_dir = self.ledger_store.paths.sprints_dir
        now_ts = self.clock_fn()
        active_rows: List[Dict[str, Any]] = []
        held_locks: Set[str] = set()
        total_rem_batches, total_rem_pct = 0, 0.0
        if sprints_dir.is_dir():
            for path in sorted(sprints_dir.glob("*.json")):
                if not path.is_file() or path.name.endswith((".tmp", ".bak")):
                    continue
                led = self.ledger_store.load_ledger(path.stem)
                if not isinstance(led, dict) or not led.get("sprint_id"):
                    continue
                st = str(led.get("status") or "").strip().upper()
                if not st or st in self.TERMINAL_STATUSES:
                    continue
                upd_ep = float(led.get("updated_epoch") or 0.0)
                if upd_ep > 0.0 and (now_ts - upd_ep) > self.active_ttl_sec:
                    continue
                batches = led.get("batches") if isinstance(led.get("batches"), list) else []
                rem_files: List[str] = []
                if batches:
                    rem_b = [
                        b for b in batches
                        if isinstance(b, dict) and str(b.get("status") or "PENDING").strip().upper() not in {"DONE", "SKIPPED"}
                    ]
                    rem_batches = len(rem_b)
                    for b in rem_b:
                        rem_files.extend(str(f) for f in (b.get("expected_files") or []))
                    rem_pct = round(sum(self._lookupBurnPct(*self._resolveSlugGear(b, led), calib, rate) for b in rem_b), 3)
                else:
                    rem_batches = self.DEFAULT_SEED_BATCHES
                    unit = self._lookupBurnPct(*self._resolveSlugGear(led, None), calib, rate)
                    rem_pct = round(rem_batches * unit, 3)
                locks = self.expandLockScopes(led.get("target_projects") or [], rem_files)
                held_locks.update(locks)
                total_rem_batches += rem_batches
                total_rem_pct += rem_pct
                active_rows.append({
                    "sprint_id": str(led["sprint_id"]), "status": st,
                    "target_projects": list(led.get("target_projects") or []),
                    "lock_scopes": locks, "remaining_batches": rem_batches, "remaining_5h_pct": rem_pct,
                })
        return {
            "active_sprints": active_rows, "active_locks": sorted(held_locks),
            "inflight_remaining_batches": total_rem_batches, "inflight_remaining_pct": round(total_rem_pct, 3),
        }

    @classmethod
    def _parsePctValue(cls, raw_val: Any) -> Optional[float]:
        """Parse an optional [0, 100] quota percentage float or return None."""
        if raw_val is None or isinstance(raw_val, bool) or raw_val == "":
            return None
        try:
            val = float(raw_val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid 5h quota percentage: {raw_val!r}") from exc
        if not math.isfinite(val) or val < 0.0 or val > 100.0:
            raise ValueError(f"5h quota percentage out of [0, 100] bounds: {raw_val!r}")
        return round(val, 3)

    def _resolveItemPct(
        self,
        item: Mapping[str, Any],
        rate: float,
        calibration: Optional[Mapping[str, Any]],
        override_rate: bool = False,
    ) -> float:
        """Compute effective 5h pct for a queued item using calibration or rate."""
        if item.get("explicit_5h_pct") and item.get("estimated_5h_pct") is not None:
            return round(float(item["estimated_5h_pct"]), 3)
        pay = item.get("payload")
        if isinstance(pay, Mapping) and (calibration is not None or override_rate):
            cost_pay = dict(pay)
            if item.get("seed_gear_synthesized"):
                cost_pay["_seed_gear_synthesized"] = True
            exp_b = int(item["estimated_batches"]) if item.get("explicit_batches") and item.get("estimated_batches") else None
            _, pct = self.estimatePayloadCost(
                str(item.get("kind") or "seed"), cost_pay, pct_per_batch=rate,
                explicit_batches=exp_b, calibration=None if override_rate else calibration,
            )
            return pct
        if item.get("estimated_5h_pct") is not None:
            return round(float(item["estimated_5h_pct"]), 3)
        return round(int(item.get("estimated_batches") or self.DEFAULT_SEED_BATCHES) * rate, 3)

    def _evaluateCandidate(
        self,
        item: Mapping[str, Any],
        current_5h_pct: Optional[float],
        inflight: Mapping[str, Any],
        rate: float,
        calibration: Optional[Mapping[str, Any]] = None,
        override_rate: bool = False,
    ) -> Dict[str, Any]:
        """Evaluate one queued item against <75% current, <=80% projected, and locks."""
        held = set(inflight.get("active_locks") or ())
        item_locks = self.expandLockScopes(item.get("lock_scopes") or item.get("target_projects") or [])
        conflicts = sorted(held.intersection(item_locks))
        cand_pct = self._resolveItemPct(item, rate, calibration, override_rate=override_rate)
        rem_pct = float(inflight.get("inflight_remaining_pct") or 0.0)
        proj_pct = round(current_5h_pct + rem_pct + cand_pct, 3) if current_5h_pct is not None else None
        if current_5h_pct is None:
            return {"eligible": False, "reason": "quota_unsampled", "conflicts": conflicts, "projected_5h_pct": None, "candidate_5h_pct": cand_pct}
        if current_5h_pct >= self.MAX_CURRENT_5H_ADMIT_PCT:
            return {"eligible": False, "reason": "current_5h_cap_reached", "conflicts": conflicts, "projected_5h_pct": proj_pct, "candidate_5h_pct": cand_pct}
        if conflicts:
            return {"eligible": False, "reason": "lock_conflict", "conflicts": conflicts, "projected_5h_pct": proj_pct, "candidate_5h_pct": cand_pct}
        if proj_pct is not None and proj_pct > self.MAX_PROJECTED_5H_PCT:
            return {"eligible": False, "reason": "projected_5h_exceeds_80_cap", "conflicts": [], "projected_5h_pct": proj_pct, "candidate_5h_pct": cand_pct}
        return {"eligible": True, "reason": "admissible", "conflicts": [], "projected_5h_pct": proj_pct, "candidate_5h_pct": cand_pct}

    def listQueue(
        self,
        current_5h_pct: Optional[float] = None,
        pct_per_batch: Optional[float] = None,
        include_history: bool = False,
    ) -> Dict[str, Any]:
        """Return FIFO queue items annotated with lock and 80%-cap drain readiness."""
        norm_pct = self._parsePctValue(current_5h_pct)
        override = pct_per_batch is not None
        rate = max(0.1, float(pct_per_batch if override else self.pct_per_batch))
        calib = None if override else self.loadCalibration()
        inflight = self.collectInflightState(pct_per_batch=pct_per_batch, calibration=calib)
        with self._QUEUE_LOCK:
            state = self._loadUnsafe()
            raw_items = list(state.get("items") or [])
            history = list(state.get("history") or []) if include_history else []
        annotated: List[Dict[str, Any]] = []
        for item in raw_items:
            verdict = self._evaluateCandidate(item, norm_pct, inflight, rate, calib, override)
            annotated.append({**item, "estimated_5h_pct": verdict["candidate_5h_pct"], "admission": verdict})
        out: Dict[str, Any] = {
            "ok": True,
            "queue_path": self.paths.format_rel(self._queue_path),
            "calibration_loaded": calib is not None,
            "queued_count": len(annotated),
            "current_5h_pct": norm_pct,
            "max_current_5h_pct": self.MAX_CURRENT_5H_ADMIT_PCT,
            "max_projected_5h_pct": self.MAX_PROJECTED_5H_PCT,
            **inflight,
            "items": annotated,
        }
        if include_history:
            out["history"] = history
        return out

    def _commitAdmitted(
        self,
        state: Dict[str, Any],
        items: List[Dict[str, Any]],
        idx: int,
        verdict: Mapping[str, Any],
        dry_run: bool,
        session_id: Optional[str],
        chat_scope: Optional[str],
        stage_pending_launch: bool,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """Finalize admitted queue entry, update history, and stage launch."""
        admitted = dict(items[idx])
        admitted["status"] = "ADMITTED"
        admitted["admitted_at"] = self._utcNowIso()
        admitted["estimated_5h_pct"] = verdict["candidate_5h_pct"]
        admitted["projected_5h_pct"] = verdict["projected_5h_pct"]
        if session_id:
            admitted["admitted_by_session"] = str(session_id)
        if chat_scope:
            admitted["admitted_chat_scope"] = str(chat_scope)
        launch_rec: Optional[Dict[str, Any]] = None
        if not dry_run:
            items.pop(idx)
            hist = list(state.get("history") or [])
            hist.append({k: v for k, v in admitted.items() if k != "payload"})
            state["items"] = items
            state["history"] = hist[-self.MAX_HISTORY_ITEMS :]
            self._saveUnsafe(state)
            if stage_pending_launch:
                launch_rec = CaptureParser(self.paths).write_pending_sprint_launch(
                    str(admitted.get("kind") or "seed"),
                    dict(admitted["payload"]),
                    source_file="sprint_queue",
                )
        return admitted, launch_rec

    def admitNext(
        self,
        current_5h_pct: Optional[float] = None,
        pct_per_batch: Optional[float] = None,
        dry_run: bool = False,
        session_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        stage_pending_launch: bool = False,
    ) -> Dict[str, Any]:
        """Admit first FIFO lock-disjoint item under <75% current and <=80% cap."""
        norm_pct = self._parsePctValue(current_5h_pct)
        override = pct_per_batch is not None
        rate = max(0.1, float(pct_per_batch if override else self.pct_per_batch))
        calib = None if override else self.loadCalibration()
        with self._QUEUE_LOCK:
            inflight = self.collectInflightState(pct_per_batch=pct_per_batch, calibration=calib)
            state = self._loadUnsafe()
            items = list(state.get("items") or [])
            base_res = {
                "ok": True, "admitted": False, "dry_run": bool(dry_run), "item": None,
                "calibration_loaded": calib is not None, "current_5h_pct": norm_pct,
                "max_current_5h_pct": self.MAX_CURRENT_5H_ADMIT_PCT,
                "max_projected_5h_pct": self.MAX_PROJECTED_5H_PCT,
                **inflight, "queued_count": len(items),
            }
            if not items:
                return {**base_res, "reason": "queue_empty", "projected_5h_pct": norm_pct}
            if norm_pct is None:
                return {**base_res, "reason": "quota_unsampled", "projected_5h_pct": None}
            if norm_pct >= self.MAX_CURRENT_5H_ADMIT_PCT:
                v0 = self._evaluateCandidate(items[0], norm_pct, inflight, rate, calib, override)
                return {**base_res, "reason": "current_5h_cap_reached", "projected_5h_pct": v0["projected_5h_pct"]}
            first_reason, first_proj = "no_eligible_candidate", None
            for idx, cand in enumerate(items):
                verdict = self._evaluateCandidate(cand, norm_pct, inflight, rate, calib, override)
                if first_proj is None:
                    first_proj, first_reason = verdict["projected_5h_pct"], str(verdict["reason"])
                if not verdict["eligible"]:
                    continue
                admitted, launch_rec = self._commitAdmitted(
                    state, items, idx, verdict, dry_run, session_id, chat_scope, stage_pending_launch
                )
                return {
                    **base_res, "admitted": True, "reason": "admitted", "item": admitted,
                    "candidate_5h_pct": verdict["candidate_5h_pct"],
                    "projected_5h_pct": verdict["projected_5h_pct"],
                    "queued_count": len(items), "pending_launch": launch_rec,
                }
            return {**base_res, "reason": first_reason, "projected_5h_pct": first_proj}

    def peekStatusSummary(
        self, current_5h_pct: Optional[float] = None, max_preview: int = 5
    ) -> Dict[str, Any]:
        """Build lightweight sprint queue telemetry summary for GET /status."""
        snap = self.listQueue(current_5h_pct=current_5h_pct)
        preview = [
            {
                "queue_id": it["queue_id"],
                "sprint_id": it["sprint_id"],
                "title": it["title"],
                "kind": it["kind"],
                "target_projects": it["target_projects"],
                "estimated_batches": it["estimated_batches"],
                "estimated_5h_pct": it["estimated_5h_pct"],
                "eligible": it["admission"]["eligible"],
                "projected_5h_pct": it["admission"]["projected_5h_pct"],
                "reason": it["admission"]["reason"],
            }
            for it in snap["items"][: max(1, int(max_preview))]
        ]
        return {
            "queued_count": snap["queued_count"],
            "current_5h_pct": snap["current_5h_pct"],
            "inflight_remaining_batches": snap["inflight_remaining_batches"],
            "inflight_remaining_pct": snap["inflight_remaining_pct"],
            "active_locks": snap["active_locks"],
            "can_admit_any": any(it["admission"]["eligible"] for it in snap["items"]),
            "next_items": preview,
        }

    @classmethod
    def _resolveRequest5hPct(
        cls, body: Mapping[str, Any], bridge_cls: Any = None
    ) -> Optional[float]:
        """Extract explicit 5h quota pct from body or fallback to cached bridge quota."""
        for key in ("current_5h_pct", "current5hPct", "five_hour_pct", "fiveHourPct"):
            if body.get(key) is not None:
                return cls._parsePctValue(body.get(key))
        snap = body.get("quota_snapshot") or body.get("quotaSnapshot")
        if isinstance(snap, Mapping):
            for key in ("fiveHourPct", "five_hour_pct", "current_5h_pct"):
                if snap.get(key) is not None:
                    return cls._parsePctValue(snap.get(key))
        q_stat = BridgeRuntimeCoordinator.get_quota_status(
            bridge_cls=bridge_cls,
            account_slot=body.get("account_slot", body.get("accountSlot")),
            chat_scope=str(body.get("chat_scope") or body.get("chatScope") or "") or None,
        )
        for holder in (q_stat.get("slot_snapshot"), q_stat.get("primary")):
            if isinstance(holder, Mapping):
                raw = holder.get("fiveHourPct", holder.get("five_hour_pct"))
                if raw is not None:
                    return cls._parsePctValue(raw)
        return None

    def executeLedgerOp(
        self, op: str, body: Mapping[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch queue_enqueue, queue_list, queue_admit, queue_remove, and queue_clear."""
        clean_op = str(op or "").strip().lower()
        try:
            if clean_op == "queue_enqueue":
                cand = body.get("payload") or body.get("seed") or body.get("manifest")
                entry = self.enqueue(
                    payload=cand if isinstance(cand, Mapping) else None,
                    raw_text=body.get("raw_text") if isinstance(body.get("raw_text"), str) else None,
                    estimated_batches=body.get("estimated_batches"),
                    estimated_5h_pct=body.get("estimated_5h_pct"),
                    source_label=str(body.get("source_label") or "bridge"),
                )
                snap = self.listQueue(current_5h_pct=self._resolveRequest5hPct(body, bridge_cls))
                return 200, {"ok": True, "op": clean_op, "enqueued": True, "item": entry, "queued_count": snap["queued_count"]}
            if clean_op == "queue_list":
                pct = self._resolveRequest5hPct(body, bridge_cls)
                res = self.listQueue(
                    current_5h_pct=pct,
                    pct_per_batch=body.get("pct_per_batch"),
                    include_history=bool(body.get("include_history", False)),
                )
                return 200, {"op": clean_op, **res}
            if clean_op == "queue_admit":
                pct = self._resolveRequest5hPct(body, bridge_cls)
                res = self.admitNext(
                    current_5h_pct=pct,
                    pct_per_batch=body.get("pct_per_batch"),
                    dry_run=bool(body.get("dry_run", False)),
                    session_id=body.get("session_id") or body.get("sessionId"),
                    chat_scope=body.get("chat_scope") or body.get("chatScope"),
                    stage_pending_launch=bool(body.get("stage_pending_launch", False)),
                )
                return 200, {"op": clean_op, **res}
            if clean_op == "queue_remove":
                sel = str(body.get("queue_id") or body.get("sprint_id") or body.get("sprintId") or "").strip()
                if not sel:
                    return 400, {"ok": False, "error": "queue_remove requires sprint_id or queue_id."}
                removed = self.remove(sel)
                if removed is None:
                    return 404, {"ok": False, "removed": False, "error": f"Queued sprint not found: {sel!r}"}
                return 200, {"ok": True, "op": clean_op, "removed": True, "item": removed}
            if clean_op == "queue_clear":
                cleared = self.clear(include_history=bool(body.get("include_history", False)))
                return 200, {"ok": True, "op": clean_op, "cleared_count": cleared, "queued_count": 0}
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        return 400, {"ok": False, "error": f"Unsupported sprint queue op: {clean_op!r}"}
