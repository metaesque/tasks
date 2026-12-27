"""Resolves 4-tier capability ladder, profile gear scoping, and fallback."""

import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


class ModelTierResolver:
    """Resolves tier, model, and gear routing from config/model_tiers.json."""

    DEFAULT_LADDER = ("frontier", "standard", "mechanical", "fast")
    VALID_GEARS = ("XHIGH", "HIGH", "MED", "LOW", "NONE")
    WEB_THINKING_LEVELS = ("LOW", "MED", "HIGH")
    API_PROFILES = ("openclaw_api", "api")
    DEFAULT_CONFIG_REL = Path("config") / "model_tiers.json"
    BUILTIN_DEFAULT_CONFIG: Dict[str, Any] = {
        "schema_version": 1,
        "provider": "gemini_web",
        "default_tier": "standard",
        "web_thinking_levels": ["LOW", "MED", "HIGH"],
        "api_only_gears": ["XHIGH"],
        "api_profiles": ["openclaw_api", "api"],
        "ladder": ["frontier", "standard", "mechanical", "fast"],
        "model_families": {
            "carbon": {"supports_thinking_levels": True},
            "neon": {"supports_thinking_levels": True},
            "hydrogen": {"supports_thinking_levels": True},
            "gemma": {"supports_thinking_levels": True},
            "auto": {"supports_thinking_levels": False},
            "llama-scout": {"supports_thinking_levels": False},
        },
        "tier_defaults": {
            "frontier": {
                "model": "4 Carbon",
                "slug": "4-carbon",
                "gear": "HIGH",
                "api_gear": "XHIGH",
            },
            "standard": {"model": "4 Neon", "slug": "4-neon", "gear": "HIGH"},
            "mechanical": {"model": "4 Neon", "slug": "4-neon", "gear": "MED"},
            "fast": {"model": "4 Hydrogen", "slug": "4-hydrogen", "gear": "LOW"},
        },
        "routine_defaults": {
            "impl": {
                "seed_tier": "mechanical",
                "recon_tier": "mechanical",
                "blueprint_tier": "standard",
                "state_machine_tier": "standard",
                "batch_tier": "mechanical",
            },
            "design": {"seed_tier": "standard", "batch_tier": "standard"},
            "audit": {"seed_tier": "standard", "batch_tier": "standard"},
            "corpus": {"seed_tier": "mechanical", "batch_tier": "mechanical"},
        },
        "repair_escalation": {
            "consecutive_strikes": 2,
            "strike_sources": ["test_repair", "syntax_422_repair"],
            "target_tier": "frontier",
            "target_model": "4 Carbon",
            "target_slug": "4-carbon",
            "target_gear": "HIGH",
            "allow_family_switch": True,
        },
        "gear_to_tier": {
            "XHIGH": "frontier",
            "HIGH": "standard",
            "MED": "mechanical",
            "LOW": "fast",
            "NONE": "fast",
        },
        "neon_quota_fallback": {
            "source_slugs": ["4-neon"],
            "source_gears": ["XHIGH", "HIGH", "MED"],
            "target_tier": "frontier",
            "target_model": "4 Carbon",
            "target_slug": "4-carbon",
            "target_gear": "HIGH",
        },
        "expected_catalog": {"models": []},
        "review_files": [
            "config/model_tiers.json",
            "AGENTS.md",
            "config/prompts/profiles/gemini_web.md",
            "config/prompts/sprint_plan.md",
        ],
    }

    def __init__(
        self,
        projects_root: Optional[Path] = None,
        config_path: Optional[Path] = None,
    ) -> None:
        """Initialize resolver with workspace root or explicit config_path."""
        base_root = (
            Path(projects_root).resolve()
            if projects_root is not None
            else Path(__file__).resolve().parents[5]
        )
        self.projects_root = base_root
        self._explicit_config = config_path is not None
        self.config_path = (
            Path(config_path).resolve()
            if config_path is not None
            else (base_root / self.DEFAULT_CONFIG_REL)
        )
        self._config_cache: Optional[Dict[str, Any]] = None

    def loadConfig(self, reload: bool = False) -> Dict[str, Any]:
        """Load model_tiers.json or return built-in defaults when absent."""
        if self._config_cache is not None and not reload:
            return self._config_cache
        if not self.config_path.is_file() and not self._explicit_config:
            self._config_cache = copy.deepcopy(self.BUILTIN_DEFAULT_CONFIG)
            return self._config_cache
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected JSON object in {self.config_path}")
        self._config_cache = raw
        return raw

    @classmethod
    def slugifyModel(cls, raw_model: str) -> str:
        """Normalize a Gemini model label or slug into lowercase hyphen slug."""
        clean = re.sub(r"\s+", " ", str(raw_model or "")).strip().lower()
        clean = re.sub(r"^gemini[\s_-]+", "", clean)
        return re.sub(r"[^a-z0-9]+", "-", clean).strip("-")

    def supportsThinkingLevels(self, model: Optional[str]) -> bool:
        """Return True when model or family supports explicit thinking levels."""
        slug = self.slugifyModel(str(model or ""))
        if not slug:
            return True
        cfg = self.loadConfig()
        for entry in cfg.get("expected_catalog", {}).get("models", []):
            entry_slug = self.slugifyModel(entry.get("slug") or entry.get("label", ""))
            if entry_slug == slug:
                if isinstance(entry.get("supports_thinking_levels"), bool):
                    return bool(entry["supports_thinking_levels"])
                return bool(entry.get("thinking_levels"))
        families = (
            cfg.get("model_families")
            or self.BUILTIN_DEFAULT_CONFIG["model_families"]
        )
        if slug in families and isinstance(families[slug], dict):
            return bool(families[slug].get("supports_thinking_levels", True))
        tokens = set(slug.split("-"))
        for fam_key, fam_spec in families.items():
            if not isinstance(fam_spec, dict):
                continue
            fam_slug = self.slugifyModel(fam_key)
            fam_parts = set(fam_slug.split("-"))
            if fam_slug == slug or fam_parts.issubset(tokens):
                return bool(fam_spec.get("supports_thinking_levels", True))
        return True

    def formatEffortHeader(self, model: Optional[str], gear: Optional[str]) -> str:
        """Return '[GEAR]' header when model supports thinking levels, else ''."""
        if not self.supportsThinkingLevels(model):
            return ""
        clean = str(gear or "").strip().strip("[]").upper()
        if clean == "MEDIUM":
            clean = "MED"
        if not clean or clean == "NONE":
            return ""
        return f"[{clean}]"

    def isApiProfile(self, profile: Optional[str] = None) -> bool:
        """Return True when profile supports API-only gears such as XHIGH."""
        cfg = self.loadConfig()
        eff = str(profile or cfg.get("provider") or "gemini_web").strip().lower()
        allowed = {
            str(p).strip().lower()
            for p in cfg.get("api_profiles", self.API_PROFILES)
        }
        return eff in allowed or eff.endswith("_api")

    def normalizeTier(self, raw_tier: Any) -> Tuple[Optional[str], Optional[str]]:
        """Validate optional tier token against the configured 4-tier ladder."""
        if raw_tier is None or (isinstance(raw_tier, str) and not raw_tier.strip()):
            return None, None
        if not isinstance(raw_tier, str):
            return None, "'tier' must be a string."
        cfg = self.loadConfig()
        ladder = tuple(str(t).lower() for t in cfg.get("ladder", self.DEFAULT_LADDER))
        cleaned = raw_tier.strip().lower()
        if cleaned not in ladder:
            allowed = ", ".join(ladder)
            return None, f"Invalid tier {raw_tier!r}; expected one of: {allowed}."
        return cleaned, None

    def tierForGear(self, gear: str) -> str:
        """Map a normalized thinking gear token to its capability tier."""
        cfg = self.loadConfig()
        clean_gear = str(gear or "MED").strip().strip("[]").upper()
        if clean_gear == "MEDIUM":
            clean_gear = "MED"
        mapping = cfg.get("gear_to_tier", {})
        return str(mapping.get(clean_gear, "mechanical")).lower()

    def resolveRoutineTier(
        self,
        kind: str = "impl",
        role: str = "batch",
        is_batch: Optional[bool] = None,
    ) -> str:
        """Resolve default 4-Neon capability tier for unpinned seeds or batches."""
        cfg = self.loadConfig()
        defaults_map = self.BUILTIN_DEFAULT_CONFIG["routine_defaults"]
        routine = cfg.get("routine_defaults") or defaults_map
        clean_kind = str(kind or "impl").strip().lower() or "impl"
        base_entry = defaults_map.get(clean_kind) or defaults_map["impl"]
        cfg_entry = routine.get(clean_kind) or routine.get("impl") or {}
        entry = (
            {**base_entry, **cfg_entry}
            if isinstance(cfg_entry, dict)
            else dict(base_entry)
        )
        clean_role = str(role or "batch").strip().lower()
        batch_mode = is_batch if isinstance(is_batch, bool) else (clean_role == "batch")
        if batch_mode:
            raw_tier = entry.get("batch_tier") or (
                "mechanical" if clean_kind in ("impl", "corpus") else "standard"
            )
        else:
            role_key = f"{clean_role}_tier"
            raw_tier = (
                entry.get(role_key)
                or entry.get("seed_tier")
                or cfg.get("default_tier")
                or "standard"
            )
        norm_tier, err = self.normalizeTier(raw_tier)
        if err is None and norm_tier and norm_tier != "frontier":
            return norm_tier
        return "mechanical" if (batch_mode and clean_kind in ("impl", "corpus")) else "standard"

    def _clampGearForProfile(
        self, gear: str, defaults: Dict[str, Any], is_api: bool
    ) -> str:
        """Scope XHIGH strictly to API profiles and clamp web gears to HIGH."""
        if is_api:
            return gear
        api_only = {
            str(g).strip().upper()
            for g in self.loadConfig().get("api_only_gears", ["XHIGH"])
        }
        if gear in api_only:
            web_def = str(defaults.get("gear") or "HIGH").strip().upper()
            return "HIGH" if web_def in api_only else web_def
        return gear

    def resolveExecutionTarget(
        self,
        tier: Optional[str] = None,
        gear: Optional[str] = None,
        model: Optional[str] = None,
        active_model: Optional[str] = None,
        profile: Optional[str] = None,
        kind: str = "impl",
        role: str = "batch",
        is_batch: Optional[bool] = None,
        repair_strikes: int = 0,
        neon_quota_exhausted: bool = False,
    ) -> Dict[str, Any]:
        """Resolve tier, model, slug, and profile-scoped gear with 4-Neon defaults."""
        cfg = self.loadConfig()
        eff_prof = str(profile or cfg.get("provider") or "gemini_web").strip().lower()
        is_api = self.isApiProfile(eff_prof)
        clean_gear = str(gear or "").strip().strip("[]").upper()
        if clean_gear == "MEDIUM":
            clean_gear = "MED"
        norm_tier, err = self.normalizeTier(tier)
        if err is not None:
            raise ValueError(err)
        explicit_model = str(model or "").strip()
        strikes = 0 if isinstance(repair_strikes, bool) else max(0, int(repair_strikes or 0))
        esc_cfg = cfg.get("repair_escalation") or self.BUILTIN_DEFAULT_CONFIG["repair_escalation"]
        esc_threshold = max(1, int(esc_cfg.get("consecutive_strikes") or 2))
        escalated = bool(strikes >= esc_threshold and not explicit_model)
        if escalated:
            eff_tier = str(esc_cfg.get("target_tier") or "frontier").strip().lower()
        elif norm_tier:
            eff_tier = norm_tier
        elif clean_gear in self.VALID_GEARS:
            eff_tier = self.tierForGear(clean_gear)
        else:
            eff_tier = self.resolveRoutineTier(kind=kind, role=role, is_batch=is_batch)
        base_defs = dict(cfg.get("tier_defaults", {}).get(eff_tier, {}))
        prof_defs = (
            cfg.get("profile_overrides", {})
            .get(eff_prof, {})
            .get("tier_defaults", {})
            .get(eff_tier, {})
        )
        defaults = {**base_defs, **prof_defs}
        def_gear = (
            str(defaults.get("api_gear") or defaults.get("gear") or "MED")
            if is_api
            else str(defaults.get("gear") or "MED")
        ).upper()
        raw_gear = (
            str(esc_cfg.get("target_gear") or def_gear).upper()
            if escalated
            else (clean_gear if clean_gear in self.VALID_GEARS else def_gear)
        )
        eff_gear = self._clampGearForProfile(raw_gear, base_defs, is_api)
        kv_retained = False
        if explicit_model:
            eff_model = explicit_model
        elif escalated:
            eff_model = str(esc_cfg.get("target_model") or defaults.get("model") or "4 Carbon")
        elif not norm_tier and active_model and self._is_kv_compatible(
            active_model, eff_gear, is_api=is_api
        ):
            eff_model = str(active_model).strip()
            kv_retained = True
        else:
            eff_model = str(defaults.get("model", "4 Neon"))
            if eff_tier != "frontier" and self.slugifyModel(eff_model) == "4-carbon":
                eff_model = "4 Neon"
        fallback_used = False
        if neon_quota_exhausted and not explicit_model:
            fb = self.applyNeonQuotaFallback(eff_model, eff_gear, quota_throttled=True)
            if fb.get("fallback_used"):
                eff_tier = str(fb["tier"])
                eff_model = str(fb["model"])
                eff_gear = self._clampGearForProfile(str(fb["gear"]), base_defs, is_api)
                kv_retained = False
                fallback_used = True
        supports_tl = self.supportsThinkingLevels(eff_model)
        if not supports_tl:
            eff_gear = "NONE"
        return {
            "tier": eff_tier,
            "model": eff_model,
            "slug": self.slugifyModel(eff_model),
            "gear": eff_gear,
            "supports_thinking_levels": supports_tl,
            "effort_header": self.formatEffortHeader(eff_model, eff_gear),
            "profile": eff_prof,
            "kv_affinity_retained": kv_retained,
            "escalated": escalated,
            "fallback_used": fallback_used,
        }

    def escalateOneTier(
        self, current_tier: str, profile: Optional[str] = None
    ) -> Dict[str, Any]:
        """Escalate one step upward along the ladder (fast -> ... -> frontier)."""
        cfg = self.loadConfig()
        ladder = [str(t).lower() for t in cfg.get("ladder", self.DEFAULT_LADDER)]
        cur = str(current_tier or "mechanical").strip().lower()
        if cur not in ladder:
            cur = "mechanical"
        idx = ladder.index(cur)
        next_idx = max(0, idx - 1)
        target = self.resolveExecutionTarget(tier=ladder[next_idx], profile=profile)
        target["escalated"] = next_idx < idx
        target["previous_tier"] = cur
        return target

    def applyNeonQuotaFallback(
        self, model: str, gear: str, quota_throttled: bool = True
    ) -> Dict[str, Any]:
        """Fallback from 4 Neon to 4 Carbon HIGH when 4 Neon quota is exhausted."""
        cfg = self.loadConfig()
        fb = cfg.get("neon_quota_fallback", {})
        slug = self.slugifyModel(model)
        clean_gear = str(gear or "HIGH").strip().strip("[]").upper()
        if clean_gear == "MEDIUM":
            clean_gear = "MED"
        src_slugs = {self.slugifyModel(s) for s in fb.get("source_slugs", ["4-neon"])}
        src_gears = {
            str(g).upper() for g in fb.get("source_gears", ["XHIGH", "HIGH", "MED"])
        }
        if quota_throttled and slug in src_slugs and clean_gear in src_gears:
            target_model = str(fb.get("target_model", "4 Carbon"))
            target_gear = str(fb.get("target_gear", "HIGH"))
            return {
                "fallback_used": True,
                "tier": str(fb.get("target_tier", "frontier")),
                "model": target_model,
                "slug": self.slugifyModel(target_model),
                "gear": target_gear,
            }
        return {
            "fallback_used": False,
            "tier": self.tierForGear(clean_gear or "MED"),
            "model": str(model or "4 Neon").strip(),
            "slug": slug,
            "gear": clean_gear or "HIGH",
        }

    def _is_kv_compatible(
        self, active_model: str, target_gear: str, is_api: bool = False
    ) -> bool:
        """Return True when active_model supports target_gear in expected_catalog."""
        cfg = self.loadConfig()
        active_slug = self.slugifyModel(active_model)
        for entry in cfg.get("expected_catalog", {}).get("models", []):
            entry_slug = self.slugifyModel(entry.get("slug") or entry.get("label", ""))
            if entry_slug == active_slug:
                if entry.get("supports_thinking_levels") is False:
                    return False
                levels = {str(lvl).upper() for lvl in entry.get("thinking_levels", [])}
                if is_api:
                    levels.add("XHIGH")
                return not entry.get("disabled", False) and target_gear in levels
        return False

    load_config = loadConfig
    slugify_model = slugifyModel
    is_api_profile = isApiProfile
    normalize_tier = normalizeTier
    tier_for_gear = tierForGear
    resolve_routine_tier = resolveRoutineTier
    resolve_execution_target = resolveExecutionTarget
    escalate_one_tier = escalateOneTier
    apply_neon_quota_fallback = applyNeonQuotaFallback
    supports_thinking_levels = supportsThinkingLevels
    format_effort_header = formatEffortHeader
