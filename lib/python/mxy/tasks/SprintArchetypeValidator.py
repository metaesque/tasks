"""Archetype kind, model-tier routing, post_batch_hook, and batch input validator."""

import re
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple


class SprintArchetypeValidator:
    """Validates sprint kind archetypes, model tiers, hooks, and input_files."""

    VALID_KINDS = ("impl", "design", "corpus", "audit")
    DEFAULT_KIND = "impl"
    VALID_SPRINT_GEARS = ("XHIGH", "HIGH", "MED", "LOW")
    VALID_ATTACH_GEARS = ("XHIGH", "HIGH", "MED", "LOW", "NONE")
    VALID_TIERS = ("frontier", "standard", "mechanical", "fast")
    VALID_AUTONOMY_MODES = ("yolo", "manual")
    DEFAULT_MAX_DISCOVERY_TURNS = 1
    MIN_DISCOVERY_TURNS = 0
    MAX_DISCOVERY_TURNS = 3
    POST_BATCH_HOOK_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
    PROJECT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
    LOCAL_RAW_FILE_RE = re.compile(
        r"^(?:/raw-file(?:[/?#]|$)|https?://(?:127\.0\.0\.1|localhost)(?::\d+)?/raw-file(?:[/?#]|$))"
    )
    INT_STR_RE = re.compile(r"^-?\d+$")
    FORBIDDEN_SEGMENTS = frozenset(
        {".git", "__pycache__", ".venv", "venv", "env", "node_modules"}
    )
    FORBIDDEN_SUFFIXES = (".bak", ".done", ".quarantined", ".tmp")
    ROOT_ALLOWED_FILES = frozenset(
        {
            "AGENTS.md",
            "project_state.json",
            "Makefile",
            ".Makefile.inherit",
            ".gitignore",
            "WORKSPACE_INTERFACE.md",
            "WORKSPACE_INVENTORY.md",
        }
    )

    @classmethod
    def normalize_kind(
        cls, raw_kind: Any, default_kind: Optional[str] = DEFAULT_KIND
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate optional 1-token sprint kind in impl, design, corpus, audit."""
        if raw_kind is None or (isinstance(raw_kind, str) and not raw_kind.strip()):
            return default_kind, None
        if not isinstance(raw_kind, str):
            return None, "'kind' must be a string."
        cleaned = raw_kind.strip().lower()
        if cleaned not in cls.VALID_KINDS:
            return (
                None,
                f"Invalid 'kind' {raw_kind!r}; expected 'impl', 'design', 'corpus', or 'audit'.",
            )
        return cleaned, None

    @classmethod
    def normalize_post_batch_hook(
        cls, raw_hook: Any, label: str = "[SPRINT]"
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate optional post_batch_hook slug matching [a-z][a-z0-9_]{1,31}."""
        if raw_hook is None:
            return None, None
        if not isinstance(raw_hook, str):
            return (
                None,
                f"{label} 'post_batch_hook' must be a string matching [a-z][a-z0-9_]{{1,31}}.",
            )
        cleaned = raw_hook.strip()
        if not cls.POST_BATCH_HOOK_RE.match(cleaned):
            return (
                None,
                f"{label} 'post_batch_hook' must match [a-z][a-z0-9_]{{1,31}} (got {raw_hook!r}).",
            )
        return cleaned, None

    @classmethod
    def normalize_gear(
        cls,
        raw_gear: Any,
        default_gear: Optional[str] = "MED",
        allow_none: bool = False,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Normalize a gear token into XHIGH, HIGH, MED, LOW (or NONE if allowed)."""
        if raw_gear is None or (isinstance(raw_gear, str) and not raw_gear.strip()):
            return default_gear, None
        if not isinstance(raw_gear, str):
            return None, "'gear' must be a string."
        cleaned = raw_gear.strip().strip("[]").strip().upper()
        if cleaned == "MEDIUM":
            cleaned = "MED"
        elif cleaned in {"EXTRA HIGH", "X-HIGH"}:
            cleaned = "XHIGH"
        allowed = cls.VALID_ATTACH_GEARS if allow_none else cls.VALID_SPRINT_GEARS
        if cleaned not in allowed:
            expected = (
                "XHIGH, HIGH, MED, LOW, or NONE"
                if allow_none
                else "XHIGH, HIGH, MED, or LOW"
            )
            return None, f"Invalid gear {raw_gear!r}; expected {expected}."
        return cleaned, None

    @classmethod
    def normalize_tier(
        cls, raw_tier: Any, label: str = "[SPRINT]"
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate optional tier in frontier, standard, mechanical, or fast."""
        if raw_tier is None or (isinstance(raw_tier, str) and not raw_tier.strip()):
            return None, None
        if not isinstance(raw_tier, str):
            return None, f"{label} 'tier' must be a string."
        cleaned = raw_tier.strip().lower()
        if cleaned not in cls.VALID_TIERS:
            return (
                None,
                f"{label} invalid 'tier' {raw_tier!r}; expected frontier, standard, mechanical, or fast.",
            )
        return cleaned, None

    @classmethod
    def normalize_model(
        cls, raw_model: Any, label: str = "[SPRINT]"
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate optional explicit model label or slug string."""
        if raw_model is None or (isinstance(raw_model, str) and not raw_model.strip()):
            return None, None
        if not isinstance(raw_model, str):
            return None, f"{label} 'model' must be a string."
        return raw_model.strip(), None

    @classmethod
    def enrich_model_routing(
        cls, raw_obj: Mapping[str, Any], out: Dict[str, Any], label: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate and attach optional tier and model routing fields onto out."""
        tier, t_err = cls.normalize_tier(raw_obj.get("tier"), label)
        if t_err is not None:
            return None, t_err
        model, m_err = cls.normalize_model(raw_obj.get("model"), label)
        if m_err is not None:
            return None, m_err
        enriched = dict(out)
        if tier is not None:
            enriched["tier"] = tier
        if model is not None:
            enriched["model"] = model
        return enriched, None

    @classmethod
    def normalize_autonomy_mode(
        cls,
        raw_mode: Any,
        default_mode: str = "yolo",
        kind: str = DEFAULT_KIND,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Normalize autonomy_mode and force manual whenever kind is design."""
        if raw_mode is None or (isinstance(raw_mode, str) and not raw_mode.strip()):
            cleaned = default_mode
        elif not isinstance(raw_mode, str):
            return None, "'autonomy_mode' must be a string."
        else:
            cleaned = raw_mode.strip().lower()
            if cleaned not in cls.VALID_AUTONOMY_MODES:
                return (
                    None,
                    f"Invalid 'autonomy_mode' {raw_mode!r}; expected 'yolo' or 'manual'.",
                )
        return ("manual", None) if kind == "design" else (cleaned, None)

    @classmethod
    def normalize_max_discovery_turns(
        cls, raw_val: Any, default_turns: int = DEFAULT_MAX_DISCOVERY_TURNS
    ) -> Tuple[Optional[int], Optional[str]]:
        """Validate and clamp max_discovery_turns into 0..3."""
        if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
            return default_turns, None
        if isinstance(raw_val, bool):
            return None, "'max_discovery_turns' must be an integer, not a boolean."
        if isinstance(raw_val, int):
            parsed = raw_val
        elif isinstance(raw_val, str) and cls.INT_STR_RE.match(raw_val.strip()):
            parsed = int(raw_val.strip())
        else:
            return None, f"'max_discovery_turns' must be an integer (got {raw_val!r})."
        return max(cls.MIN_DISCOVERY_TURNS, min(cls.MAX_DISCOVERY_TURNS, parsed)), None

    @classmethod
    def resolve_header_archetype(
        cls,
        parsed: Dict[str, Any],
        label: str,
        is_batch_manifest: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Resolve kind, post_batch_hook, data_only, discovery, and routing."""
        kind, k_err = cls.normalize_kind(parsed.get("kind"), cls.DEFAULT_KIND)
        if k_err is not None or kind is None:
            return None, f"{label}: {k_err}"
        hook, h_err = cls.normalize_post_batch_hook(parsed.get("post_batch_hook"), label)
        if h_err is not None:
            return None, h_err
        raw_do = parsed.get("data_only")
        if raw_do is not None and not isinstance(raw_do, bool):
            return None, f"{label} 'data_only' must be a boolean."
        data_only = (kind == "corpus") if raw_do is None else bool(raw_do)
        default_disc = (
            0
            if (kind == "corpus" and is_batch_manifest)
            else cls.DEFAULT_MAX_DISCOVERY_TURNS
        )
        max_disc, d_err = cls.normalize_max_discovery_turns(
            parsed.get("max_discovery_turns"), default_disc
        )
        if d_err is not None or max_disc is None:
            return None, f"{label}: {d_err}"
        autonomy, a_err = cls.normalize_autonomy_mode(
            parsed.get("autonomy_mode"), "yolo", kind=kind
        )
        if a_err is not None or autonomy is None:
            return None, f"{label}: {a_err}"
        meta: Dict[str, Any] = {
            "kind": kind,
            "data_only": data_only,
            "max_discovery_turns": max_disc,
            "autonomy_mode": autonomy,
        }
        if hook is not None:
            meta["post_batch_hook"] = hook
        return cls.enrich_model_routing(parsed, meta, label)

    @classmethod
    def enrich_attach_archetype(
        cls, parsed: Dict[str, Any], out: Dict[str, Any]
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate and apply kind, post_batch_hook, design locks, and routing."""
        kind, k_err = cls.normalize_kind(parsed.get("kind"), cls.DEFAULT_KIND)
        if k_err is not None or kind is None:
            return None, f"[ATTACH] {k_err}"
        hook, h_err = cls.normalize_post_batch_hook(
            parsed.get("post_batch_hook"), "[ATTACH]"
        )
        if h_err is not None:
            return None, h_err
        raw_autonomy = parsed.get("autonomy_mode")
        autonomy: Optional[str] = None
        if raw_autonomy is not None:
            autonomy, a_err = cls.normalize_autonomy_mode(
                raw_autonomy, "yolo", kind=kind
            )
            if a_err is not None or autonomy is None:
                return None, f"[ATTACH] {a_err}"
        enriched = dict(out)
        enriched["kind"] = kind
        if kind == "design":
            enriched["auto_send"] = False
            enriched["autonomy_mode"] = "manual"
        elif autonomy is not None:
            enriched["autonomy_mode"] = autonomy
        if kind == "corpus" and parsed.get("data_only") is None:
            enriched["data_only"] = True
        if hook is not None:
            enriched["post_batch_hook"] = hook
        return cls.enrich_model_routing(parsed, enriched, "[ATTACH]")

    @classmethod
    def _resolve_safe_input_path(
        cls, raw_path: Any, paths: Optional[Any], item_label: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate a workspace-relative POSIX input path against WorkspacePaths."""
        if not isinstance(raw_path, str) or not raw_path.strip():
            return None, f"{item_label} must be a non-empty workspace path string."
        trimmed = raw_path.strip()
        if "\x00" in trimmed or "\\" in trimmed or trimmed.startswith(("/", "~")):
            return None, f"Invalid path in {item_label} ({raw_path!r})."
        clean = trimmed
        while clean.startswith("./"):
            clean = clean[2:].strip()
        if not clean or clean.lower().endswith(cls.FORBIDDEN_SUFFIXES):
            return None, f"Invalid path in {item_label} ({raw_path!r})."
        if paths is not None:
            target_p, p_err = paths.resolve_safe_file_target(clean)
            if p_err is not None or target_p is None:
                return None, f"Invalid path in {item_label} ({raw_path!r}): {p_err}"
            return str(paths.format_rel(target_p)), None
        if clean in cls.ROOT_ALLOWED_FILES:
            return clean, None
        parts = clean.split("/")
        if len(parts) < 2 or not cls.PROJECT_SLUG_RE.match(parts[0]):
            return None, f"Invalid path in {item_label} ({raw_path!r})."
        if any(not seg or seg in {".", ".."} or seg in cls.FORBIDDEN_SEGMENTS for seg in parts):
            return None, f"Invalid path in {item_label} ({raw_path!r})."
        return clean, None

    @classmethod
    def _normalize_raw_file_spec(
        cls, raw_spec: Mapping[str, Any], paths: Optional[Any], item_label: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
        """Validate a streaming /raw-file binary file_spec object inside input_files."""
        raw_path = raw_spec.get("path", raw_spec.get("rel_path"))
        norm_path = ""
        if raw_path is not None:
            resolved, p_err = cls._resolve_safe_input_path(raw_path, paths, item_label)
            if p_err is not None or resolved is None:
                return None, None, p_err
            norm_path = resolved
        raw_url = next(
            (
                raw_spec[k]
                for k in ("raw_file_path", "raw_url", "raw_file_url", "url", "endpoint")
                if raw_spec.get(k) is not None
            ),
            None,
        )
        clean_url = ""
        if raw_url is not None:
            trimmed_url = raw_url.strip() if isinstance(raw_url, str) else ""
            if not trimmed_url or "\x00" in trimmed_url or not cls.LOCAL_RAW_FILE_RE.match(trimmed_url):
                return None, None, f"{item_label} has invalid '/raw-file' URL {raw_url!r}."
            clean_url = trimmed_url
        clean_name = ""
        if raw_spec.get("name") is not None:
            raw_name = raw_spec.get("name")
            clean_name = raw_name.strip() if isinstance(raw_name, str) else ""
            if (
                not clean_name
                or any(ch in clean_name for ch in ("/", "\\", "\x00"))
                or clean_name in {".", ".."}
            ):
                return None, None, f"{item_label} has invalid file 'name' {raw_name!r}."
        if not norm_path and not (clean_url and clean_name):
            return (
                None,
                None,
                f"{item_label} binary file_spec requires a safe 'path' or '/raw-file' URL with 'name'.",
            )
        spec_out = dict(raw_spec)
        if "path" in raw_spec and norm_path:
            spec_out["path"] = norm_path
        if "rel_path" in raw_spec and norm_path:
            spec_out["rel_path"] = norm_path
        if clean_name:
            spec_out["name"] = clean_name
        return spec_out, f"spec:{norm_path or clean_url}:{clean_name}", None

    @classmethod
    def validate_batch_input_files(
        cls,
        raw_batch: Mapping[str, Any],
        label: str,
        paths: Optional[Any] = None,
    ) -> Tuple[Optional[List[Any]], bool, Optional[str]]:
        """Validate optional per-batch input_files and context_files alias."""
        has_in = raw_batch.get("input_files") is not None
        has_ctx = raw_batch.get("context_files") is not None
        if not has_in and not has_ctx:
            return [], False, None
        if has_in and not isinstance(raw_batch.get("input_files"), list):
            return None, True, f"{label} 'input_files' must be a list of workspace paths."
        if has_ctx and not isinstance(raw_batch.get("context_files"), list):
            return None, True, f"{label} 'context_files' must be a list of workspace paths."
        files: List[Any] = []
        seen_keys: Set[str] = set()
        sources: List[Tuple[str, int, Any]] = []
        if has_in:
            sources.extend(("input_files", i, v) for i, v in enumerate(raw_batch["input_files"], 1))
        if has_ctx:
            sources.extend(("context_files", i, v) for i, v in enumerate(raw_batch["context_files"], 1))
        for field_name, idx, item in sources:
            item_lbl = f"{label} {field_name}[{idx}]"
            if isinstance(item, str):
                norm_rel, p_err = cls._resolve_safe_input_path(item, paths, f"{label} {field_name}")
                if p_err is not None or norm_rel is None:
                    return None, True, p_err
                key = f"path:{norm_rel}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    files.append(norm_rel)
            elif isinstance(item, Mapping):
                spec_out, key_opt, s_err = cls._normalize_raw_file_spec(item, paths, item_lbl)
                if s_err is not None or spec_out is None or key_opt is None:
                    return None, True, s_err
                if key_opt not in seen_keys:
                    seen_keys.add(key_opt)
                    files.append(spec_out)
            else:
                return None, True, f"{item_lbl} must be a non-empty path string or /raw-file spec."
        return files, True, None

    @classmethod
    def merge_batch_input_files(
        cls, target_batch: Dict[str, Any], incoming_files: List[Any]
    ) -> None:
        """Merge deduplicated per-batch input_files entries onto target_batch."""
        if not incoming_files:
            return
        combined = list(target_batch.get("input_files") or []) + list(incoming_files)
        merged, _has, err = cls.validate_batch_input_files({"input_files": combined}, "batch")
        if err is None and merged:
            target_batch["input_files"] = merged

    @classmethod
    def apply_batch_archetype(
        cls,
        raw_batch: Dict[str, Any],
        spec: Dict[str, Any],
        label: str,
        default_run_tests: bool = True,
        default_hook: Optional[str] = None,
        paths: Optional[Any] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate BatchSpec run_tests, post_batch_hook, tier/model, and inputs."""
        raw_rt = raw_batch.get("run_tests")
        if raw_rt is not None and not isinstance(raw_rt, bool):
            return None, f"{label} 'run_tests' must be a boolean."
        hook, h_err = cls.normalize_post_batch_hook(
            raw_batch.get("post_batch_hook"), label
        )
        if h_err is not None:
            return None, h_err
        in_files, _has_in, in_err = cls.validate_batch_input_files(
            raw_batch, label, paths=paths
        )
        if in_err is not None or in_files is None:
            return None, in_err
        eff_hook = hook if hook is not None else default_hook
        updated = dict(spec)
        updated.pop("context_files", None)
        if in_files:
            updated["input_files"] = in_files
        updated["run_tests"] = default_run_tests if raw_rt is None else raw_rt
        if eff_hook is not None:
            updated["post_batch_hook"] = eff_hook
        return cls.enrich_model_routing(raw_batch, updated, label)
