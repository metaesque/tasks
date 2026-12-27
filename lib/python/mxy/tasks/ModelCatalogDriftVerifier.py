"""Persists per-slot Gemini model snapshots and verifies drift vs model_tiers.json."""

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .ModelTierResolver import ModelTierResolver


class ModelCatalogDriftVerifier:
    """Compares discovered live model catalogs against config/model_tiers.json."""

    DEFAULT_CACHE_REL = Path("tasks") / "data" / "discovered_model_catalog.json"

    def __init__(
        self,
        projects_root: Optional[Path] = None,
        config_path: Optional[Path] = None,
        cache_path: Optional[Path] = None,
    ) -> None:
        """Initialize drift verifier with workspace paths and per-slot cache file."""
        self.resolver = ModelTierResolver(
            projects_root=projects_root, config_path=config_path
        )
        self.projects_root = self.resolver.projects_root
        self.cache_path = (
            Path(cache_path).resolve()
            if cache_path is not None
            else (self.projects_root / self.DEFAULT_CACHE_REL)
        )

    @classmethod
    def normalize_slot_key(cls, slot_or_url: Any) -> str:
        """Normalize an integer slot or /u/{N} URL into a canonical string slot key."""
        if isinstance(slot_or_url, int) and slot_or_url >= 0:
            return str(slot_or_url)
        raw = str(slot_or_url or "").strip()
        if raw.isdigit():
            return str(int(raw))
        marker = "/u/"
        if marker in raw:
            tail = raw.split(marker, 1)[1]
            digits = "".join(ch for ch in tail if ch.isdigit())
            if digits:
                return str(int(digits))
        return "0"

    def load_discovered_cache(self) -> Dict[str, Any]:
        """Load per-slot discovered catalog snapshots from disk cache."""
        if not self.cache_path.is_file():
            return {"schema_version": 1, "slots": {}}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"schema_version": 1, "slots": {}}
        if not isinstance(raw, dict):
            return {"schema_version": 1, "slots": {}}
        slots = raw.get("slots")
        return {
            "schema_version": int(raw.get("schema_version", 1)),
            "slots": slots if isinstance(slots, dict) else {},
        }

    def record_slot_snapshot(
        self, snapshot: Dict[str, Any], account_slot: Optional[Any] = None
    ) -> Dict[str, Any]:
        """Normalize and persist a discovered catalog snapshot for one /u/{N} slot."""
        slot_key = self.normalize_slot_key(
            account_slot
            if account_slot is not None
            else snapshot.get("accountSlot", snapshot.get("account_slot", 0))
        )
        norm_models: List[Dict[str, Any]] = []
        for item in snapshot.get("models", []):
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("name") or item.get("id") or "").strip()
            slug = ModelTierResolver.slugify_model(str(item.get("slug") or label))
            if not slug:
                continue
            raw_levels = item.get("thinkingLevels", item.get("thinking_levels", []))
            levels = [str(lvl).strip().upper() for lvl in raw_levels if str(lvl).strip()]
            norm_models.append(
                {
                    "slug": slug,
                    "label": label or slug,
                    "disabled": bool(item.get("disabled", False)),
                    "selected": bool(item.get("selected", False)),
                    "thinking_levels": levels,
                }
            )
        entry = {
            "account_slot": int(slot_key),
            "trigger_label": str(
                snapshot.get("triggerLabel") or snapshot.get("trigger_label") or ""
            ).strip(),
            "models": norm_models,
            "scraped_at_ms": int(
                snapshot.get("scrapedAtMs")
                or snapshot.get("scraped_at_ms")
                or int(time.time() * 1000)
            ),
        }
        cache = self.load_discovered_cache()
        cache["slots"][slot_key] = entry
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return entry

    def verify_snapshot(
        self, snapshot: Optional[Dict[str, Any]], account_slot: str = "0"
    ) -> Dict[str, Any]:
        """Compare one discovered slot snapshot against expected_catalog for drift."""
        cfg = self.resolver.load_config()
        review_files = list(
            cfg.get(
                "review_files",
                ModelTierResolver.BUILTIN_DEFAULT_CONFIG["review_files"],
            )
        )
        if not snapshot or not snapshot.get("models"):
            return {
                "has_drift": False,
                "severity": "none",
                "status": "unobserved",
                "drift_count": 0,
                "account_slot": int(account_slot),
                "items": [],
                "review_files": review_files,
            }
        expected_map = self._index_expected_models(cfg)
        if not expected_map:
            return {
                "has_drift": False,
                "severity": "none",
                "status": "unconfigured",
                "drift_count": 0,
                "account_slot": int(account_slot),
                "items": [],
                "review_files": review_files,
            }
        live_map = self._index_live_models(snapshot)
        items = self._diff_maps(live_map, expected_map)
        return {
            "has_drift": len(items) > 0,
            "severity": "warn" if items else "none",
            "status": "drift_detected" if items else "in_sync",
            "drift_count": len(items),
            "account_slot": int(account_slot),
            "items": items,
            "review_files": review_files,
        }

    def verify_all_cached_slots(self) -> Dict[str, Any]:
        """Run non-blocking drift checks across all cached /u/{N} account slots."""
        cache = self.load_discovered_cache()
        slots = cache.get("slots", {})
        per_slot: Dict[str, Dict[str, Any]] = {}
        total_drift = 0
        for slot_key in sorted(slots.keys(), key=lambda k: int(k) if k.isdigit() else 0):
            report = self.verify_snapshot(slots[slot_key], account_slot=slot_key)
            per_slot[slot_key] = report
            total_drift += int(report["drift_count"])
        cfg = self.resolver.load_config()
        return {
            "has_drift": total_drift > 0,
            "severity": "warn" if total_drift > 0 else "none",
            "drift_count": total_drift,
            "slot_count": len(per_slot),
            "slots": per_slot,
            "review_files": list(cfg.get("review_files", [])),
        }

    def _index_expected_models(self, cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Index expected_catalog models by canonical lowercase slug."""
        out: Dict[str, Dict[str, Any]] = {}
        for item in cfg.get("expected_catalog", {}).get("models", []):
            slug = ModelTierResolver.slugify_model(
                str(item.get("slug") or item.get("label", ""))
            )
            if not slug:
                continue
            out[slug] = {
                "slug": slug,
                "label": str(item.get("label") or slug).strip(),
                "disabled": bool(item.get("disabled", False)),
                "thinking_levels": [
                    str(lvl).strip().upper()
                    for lvl in item.get("thinking_levels", [])
                    if str(lvl).strip()
                ],
            }
        return out

    def _index_live_models(self, snapshot: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Index live discovered models by canonical lowercase slug."""
        out: Dict[str, Dict[str, Any]] = {}
        for item in snapshot.get("models", []):
            slug = ModelTierResolver.slugify_model(
                str(item.get("slug") or item.get("label", ""))
            )
            if not slug:
                continue
            raw_levels = item.get("thinking_levels", item.get("thinkingLevels", []))
            out[slug] = {
                "slug": slug,
                "label": str(item.get("label") or slug).strip(),
                "disabled": bool(item.get("disabled", False)),
                "thinking_levels": [
                    str(lvl).strip().upper() for lvl in raw_levels if str(lvl).strip()
                ],
            }
        return out

    def _diff_maps(
        self,
        live_map: Dict[str, Dict[str, Any]],
        expected_map: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Compute structured drift items between live and expected model maps."""
        items: List[Dict[str, Any]] = []
        for slug, live in live_map.items():
            exp = expected_map.get(slug)
            if exp is None:
                items.append(
                    {
                        "kind": "new_model",
                        "slug": slug,
                        "label": live["label"],
                        "detail": f"New live model {live['label']!r} ({slug}) not in expected_catalog.",
                    }
                )
                continue
            if exp["label"] and live["label"] and exp["label"].lower() != live["label"].lower():
                items.append(
                    {
                        "kind": "renamed_label",
                        "slug": slug,
                        "expected_label": exp["label"],
                        "live_label": live["label"],
                        "detail": f"Model {slug} label changed from {exp['label']!r} to {live['label']!r}.",
                    }
                )
            if live["disabled"] and not exp["disabled"]:
                items.append(
                    {
                        "kind": "disabled_model",
                        "slug": slug,
                        "label": live["label"],
                        "detail": f"Expected model {live['label']!r} ({slug}) is disabled in live UI.",
                    }
                )
            for lvl in live["thinking_levels"]:
                if exp["thinking_levels"] and lvl not in exp["thinking_levels"]:
                    items.append(
                        {
                            "kind": "new_thinking_level",
                            "slug": slug,
                            "level": lvl,
                            "detail": f"Model {live['label']!r} exposes new thinking level {lvl}.",
                        }
                    )
            for lvl in exp["thinking_levels"]:
                if live["thinking_levels"] and lvl not in live["thinking_levels"]:
                    items.append(
                        {
                            "kind": "disabled_tier",
                            "slug": slug,
                            "level": lvl,
                            "detail": f"Expected thinking level {lvl} missing/disabled on {live['label']!r}.",
                        }
                    )
        for slug, exp in expected_map.items():
            if slug not in live_map and not exp["disabled"]:
                items.append(
                    {
                        "kind": "missing_model",
                        "slug": slug,
                        "label": exp["label"],
                        "detail": f"Expected model {exp['label']!r} ({slug}) absent from live picker.",
                    }
                )
        return items
