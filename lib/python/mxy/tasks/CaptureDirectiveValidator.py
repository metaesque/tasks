"""Schema validator for Mode B [ATTACH], [SPRINT], and [SPRINT_UPDATE] directives."""

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .BatchEntropyCalibrator import BatchEntropyCalibrator
from .CaptureFenceCategoryValidator import CaptureFenceCategoryValidator
from .CaptureFilenameGate import CaptureFilenameGate
from .CaptureLaunchAndDownloadHelper import CaptureLaunchAndDownloadHelper
from .CodeValidator import CodeValidator
from .SprintArchetypeValidator import SprintArchetypeValidator
from .WorkspacePaths import WorkspacePaths


class CaptureDirectiveValidator:
    """Validates Mode B JSON directives and delegates sprint launch and download helpers."""

    VALID_EXTS = CaptureLaunchAndDownloadHelper.VALID_EXTS
    VALID_ATTACH_TARGETS = ("new", "current")
    VALID_ATTACH_MODES = ("auto", "pack", "individual")
    VALID_ATTACH_GEARS = SprintArchetypeValidator.VALID_ATTACH_GEARS
    VALID_SPRINT_KINDS = SprintArchetypeValidator.VALID_KINDS
    DEFAULT_SPRINT_KIND = SprintArchetypeValidator.DEFAULT_KIND
    POST_BATCH_HOOK_RE = SprintArchetypeValidator.POST_BATCH_HOOK_RE
    VALID_SPRINT_GEARS = SprintArchetypeValidator.VALID_SPRINT_GEARS
    VALID_AUTONOMY_MODES = ("yolo", "manual")
    VALID_SPRINT_UPDATE_OPS = (
        "split_current", "insert_next", "append", "replace_remaining", "append_manual_actions"
    )
    DEFAULT_MAX_DISCOVERY_TURNS = 1
    MIN_DISCOVERY_TURNS = 0
    MAX_DISCOVERY_TURNS = 3
    MAX_INDIVIDUAL_ATTACH_FILES = 9
    MAX_DISCOVERY_ATTACH_PROMPT_CHARS = 700
    MAX_SPRINT_BATCHES = 32

    MAX_SPRINT_ID_LEN = 16
    LEGACY_MAX_SPRINT_ID_LEN = 80
    SPRINT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,15}$")
    LEGACY_SPRINT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
    BATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,23}$")
    PROJECT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
    INT_STR_RE = re.compile(r"^-?\d+$")

    MAX_EXPECTED_FILES = 6
    MAX_EXPECTED_FILES_WITH_CONFIG = 8
    CONFIG_DOC_BONUS_MIN = 3
    CONFIG_DOC_EXTS = (".json", ".md", ".markdown")

    @classmethod
    def _validate_attach_files(
        cls, paths: WorkspacePaths, raw_files: Any, mode: str
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Validate and deduplicate [ATTACH] file paths and @bundle shorthands."""
        raw_list = [] if raw_files is None else raw_files
        if not isinstance(raw_list, list):
            return None, "[ATTACH] 'files' must be a JSON list."
        clean_files: List[str] = []
        for idx, item in enumerate(raw_list, 1):
            if not isinstance(item, str) or not item.strip():
                return None, f"[ATTACH] files[{idx}] must be a non-empty string."
            tok = item.strip()
            expanded_rel, _proj, sh_err = paths.expand_attach_shorthand(tok)
            if sh_err is not None or expanded_rel is None:
                return None, sh_err or f"Invalid [ATTACH] shorthand: {tok}"
            target_p, p_err = paths.resolve_safe_file_target(expanded_rel)
            if p_err is not None or target_p is None:
                return None, f"Invalid path in [ATTACH] files ({tok!r}): {p_err}"
            if tok not in clean_files:
                clean_files.append(tok)
        if mode == "individual" and len(clean_files) > cls.MAX_INDIVIDUAL_ATTACH_FILES:
            return None, f"[ATTACH] mode='individual' supports at most {cls.MAX_INDIVIDUAL_ATTACH_FILES} files; use mode='auto' or 'pack'."
        return clean_files, None

    @classmethod
    def _validate_discovery_attach(
        cls, paths: WorkspacePaths, parsed: Mapping[str, Any], clean_files: List[str], raw_prompt: str, out: Dict[str, Any]
    ) -> Optional[str]:
        """Enforce <=700-char prompt, max_discovery_turns=1, and docs/AGENTS.md on Recon ATTACH."""
        raw_disc = parsed.get("start_sprint_discovery", parsed.get("startSprintDiscovery"))
        if raw_disc is not None and not isinstance(raw_disc, bool):
            return "[ATTACH] 'start_sprint_discovery' must be a boolean."
        if not raw_disc:
            return None
        if len(raw_prompt.strip()) > cls.MAX_DISCOVERY_ATTACH_PROMPT_CHARS:
            return f"[ATTACH] start_sprint_discovery 'prompt' is {len(raw_prompt.strip())} chars (max {cls.MAX_DISCOVERY_ATTACH_PROMPT_CHARS}); keep Recon single-objective."
        seed = parsed.get("sprint_seed") if isinstance(parsed.get("sprint_seed"), Mapping) else {}
        max_disc, d_err = SprintArchetypeValidator.normalize_max_discovery_turns(
            seed.get("max_discovery_turns") if "max_discovery_turns" in seed else parsed.get("max_discovery_turns"), cls.DEFAULT_MAX_DISCOVERY_TURNS
        )
        if d_err is not None or max_disc is None:
            return f"[ATTACH] {d_err}"
        norm_set = {f[2:] if f.startswith("./") else f for f in clean_files}
        projs = list(seed.get("target_projects") or parsed.get("target_projects") or ())
        if not projs:
            projs = [p for f in norm_set for p in ([f.split(":", 1)[1]] if f.startswith("@") and ":" in f else ([f.split("/", 1)[0]] if "/" in f else [])) if p and p != "config"]
        missing = [f"{p}/docs/AGENTS.md" for p in dict.fromkeys(str(x).strip() for x in projs if str(x).strip()) if (paths.projects_root / p / "docs" / "AGENTS.md").is_file() and f"{p}/docs/AGENTS.md" not in norm_set]
        if missing:
            return f"[ATTACH] start_sprint_discovery must attach target docs/AGENTS.md router(s): {', '.join(missing)}."
        out["start_sprint_discovery"], out["max_discovery_turns"] = True, max_disc
        return None

    @classmethod
    def validate_attach_directive(
        cls, paths: WorkspacePaths, validator: CodeValidator, raw_attach_text: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate an [ATTACH] ... [/ATTACH] JSON directive."""
        if not raw_attach_text.strip():
            return None, "Empty [ATTACH] directive."
        parsed, j_err = validator.validate_json_block(raw_attach_text)
        if j_err is not None:
            return None, f"Invalid JSON in [ATTACH] block: {j_err}"
        if not isinstance(parsed, dict):
            return None, "[ATTACH] payload must be a JSON object."
        target = str(parsed.get("target") or "new").strip().lower()
        if target not in cls.VALID_ATTACH_TARGETS:
            return None, f"Invalid [ATTACH] target {target!r}; expected 'new' or 'current'."
        mode = str(parsed.get("mode") or "auto").strip().lower()
        if mode not in cls.VALID_ATTACH_MODES:
            return None, f"Invalid [ATTACH] mode {mode!r}; expected 'auto', 'pack', or 'individual'."
        raw_pack = parsed.get("pack_name")
        if raw_pack is not None and not isinstance(raw_pack, str):
            return None, "[ATTACH] 'pack_name' must be a string."
        safe_pack, name_err = paths.sanitize_pack_filename(raw_pack)
        if name_err is not None or safe_pack is None:
            return None, name_err or "Invalid [ATTACH] pack_name."
        sid_hint = parsed.get("sprint_id").strip() if isinstance(parsed.get("sprint_id"), str) else ""
        pack_name = (
            CaptureLaunchAndDownloadHelper.format_short_pack_name(sprint_id=sid_hint)
            if (raw_pack is None or not raw_pack.strip()) and sid_hint
            else CaptureLaunchAndDownloadHelper.format_short_pack_name(raw_name=safe_pack)
        )
        gear, g_err = SprintArchetypeValidator.normalize_gear(parsed.get("gear"), default_gear="NONE", allow_none=True)
        if g_err is not None or gear is None:
            return None, f"[ATTACH] {g_err}"
        raw_auto = parsed.get("auto_send", False)
        if raw_auto is not None and not isinstance(raw_auto, bool):
            return None, "[ATTACH] 'auto_send' must be a boolean (true or false)."
        if parsed.get("data_only") is not None and not isinstance(parsed.get("data_only"), bool):
            return None, "[ATTACH] 'data_only' must be a boolean."
        if parsed.get("name") is not None and not isinstance(parsed.get("name"), str):
            return None, "[ATTACH] 'name' must be a string."
        clean_files, f_err = cls._validate_attach_files(paths, parsed.get("files", []), mode)
        if f_err is not None or clean_files is None:
            return None, f_err
        raw_prompt = "" if parsed.get("prompt") is None else parsed.get("prompt")
        if not isinstance(raw_prompt, str):
            return None, "[ATTACH] 'prompt' must be a string."
        if not clean_files and not raw_prompt.strip():
            return None, "[ATTACH] directive must specify non-empty 'files' and/or 'prompt'."
        out: Dict[str, Any] = {
            "target": target, "mode": mode, "pack_name": pack_name, "gear": gear,
            "auto_send": bool(raw_auto), "files": clean_files, "prompt": raw_prompt,
        }
        if isinstance(parsed.get("name"), str) and parsed["name"].strip():
            out["name"] = parsed["name"].strip()
        if isinstance(parsed.get("data_only"), bool):
            out["data_only"] = parsed["data_only"]
        disc_err = cls._validate_discovery_attach(paths, parsed, clean_files, raw_prompt, out)
        if disc_err is not None:
            return None, disc_err
        return SprintArchetypeValidator.enrich_attach_archetype(parsed, out)

    @classmethod
    def validate_append_directive(
        cls, paths: WorkspacePaths, validator: CodeValidator, raw_arg: str, raw_body: str
    ) -> Tuple[Optional[Tuple[str, Path, str]], Optional[str]]:
        """Validate a lock-safe [APPEND:rel/path] directive via AppendDirectiveApplier."""
        from mxy.tasks.AppendDirectiveApplier import AppendDirectiveApplier

        return AppendDirectiveApplier.validate_append_directive(paths, validator, raw_arg, raw_body)

    @classmethod
    def validate_mem_directive(
        cls, validator: CodeValidator, raw_mem_text: str
    ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """Validate a Mode B [MEM] ... [/MEM] directive via MemDirectiveApplier."""
        from mxy.tasks.MemDirectiveApplier import MemDirectiveApplier

        return MemDirectiveApplier.validate_mem_directive(validator, raw_mem_text)

    @classmethod
    def validate_fence_categories(
        cls, fence_or_blocks: Any, allow_historical_replay: bool = False
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate single-category Mode B fence purity and new-file '_and_' gate."""
        if isinstance(fence_or_blocks, str):
            return CaptureFenceCategoryValidator.validateRawFence(
                fence_or_blocks, allow_historical_replay=allow_historical_replay
            )
        if isinstance(fence_or_blocks, Mapping):
            cat, cat_err = CaptureFenceCategoryValidator.validateParseResult(
                fence_or_blocks, allow_historical_replay=allow_historical_replay
            )
            if cat_err is not None:
                return cat, cat_err
            fn_err = CaptureFilenameGate.validateParseResult(fence_or_blocks)
            return (None, fn_err) if fn_err is not None else (cat, None)
        return None, "Fence payload must be a raw string or parsed blocks mapping."

    @classmethod
    def _normalize_sprint_gear(
        cls, raw_gear: Any, default_gear: Optional[str] = "MED"
    ) -> Tuple[Optional[str], Optional[str]]:
        """Normalize a sprint batch gear token into HIGH, MED, or LOW."""
        return SprintArchetypeValidator.normalize_gear(raw_gear, default_gear)

    @classmethod
    def normalize_manual_action(cls, raw_item: Any) -> Optional[Dict[str, str]]:
        """Normalize a manual action string or dict into {'title', 'command', 'note'}."""
        if isinstance(raw_item, str):
            title = raw_item.strip()
            return {"title": title, "command": "", "note": ""} if title else None
        if not isinstance(raw_item, dict):
            return None
        raw_title = next(
            (raw_item[k] for k in ("title", "label", "description", "action") if raw_item.get(k) is not None),
            None,
        )
        raw_cmd = next(
            (raw_item[k] for k in ("command", "cmd", "copy_text") if raw_item.get(k) is not None),
            None,
        )
        raw_note = next(
            (raw_item[k] for k in ("note", "reason", "details") if raw_item.get(k) is not None),
            None,
        )
        if any(v is not None and not isinstance(v, str) for v in (raw_title, raw_cmd, raw_note)):
            return None
        title = raw_title.strip() if isinstance(raw_title, str) else ""
        if not title:
            return None
        return {
            "title": title, "command": raw_cmd.strip() if isinstance(raw_cmd, str) else "",
            "note": raw_note.strip() if isinstance(raw_note, str) else ""
        }

    @classmethod
    def validate_manual_actions(
        cls, raw_actions: Any, context_label: str, field_name: str = "manual_actions"
    ) -> Tuple[Optional[List[Dict[str, str]]], Optional[str]]:
        """Validate and deduplicate manual_actions or append_manual_actions lists."""
        if raw_actions is None:
            return [], None
        if not isinstance(raw_actions, list):
            return None, f"{context_label} '{field_name}' must be a list."
        actions: List[Dict[str, str]] = []
        seen_keys: Set[Tuple[str, str]] = set()
        for idx, item in enumerate(raw_actions, 1):
            norm = cls.normalize_manual_action(item)
            if norm is None:
                return None, f"{context_label} {field_name}[{idx}] must be a non-empty string or {{title, command, note}} object."
            key = (norm["title"].lower(), norm["command"].lower())
            if key not in seen_keys:
                seen_keys.add(key)
                actions.append(norm)
        return actions, None

    @classmethod
    def _validate_sprint_target_projects(
        cls, raw_projects: Any, context_label: str
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Validate non-empty target_projects list of project slugs."""
        if not isinstance(raw_projects, list) or len(raw_projects) == 0:
            return (
                None,
                f"{context_label} 'target_projects' must be a non-empty list of project names.",
            )
        target_projects: List[str] = []
        for idx, p_item in enumerate(raw_projects, 1):
            p_slug = p_item.strip() if isinstance(p_item, str) else ""
            if not p_slug or not cls.PROJECT_SLUG_RE.match(p_slug):
                return None, f"{context_label} target_projects[{idx}] is invalid ({p_item!r})."
            if p_slug not in target_projects:
                target_projects.append(p_slug)
        return target_projects, None

    @classmethod
    def _check_expected_files_cap(cls, files: List[str], context_label: str) -> Optional[str]:
        """Enforce MAX_EXPECTED_FILES (6, or 8 with >= 3 .json/.md/.markdown entries) per batch."""
        cfg_count = sum(1 for f in files if f.lower().endswith(cls.CONFIG_DOC_EXTS))
        cap = (
            cls.MAX_EXPECTED_FILES_WITH_CONFIG if cfg_count >= cls.CONFIG_DOC_BONUS_MIN
            else cls.MAX_EXPECTED_FILES
        )
        if len(files) <= cap:
            return None
        return (
            f"{context_label} 'expected_files' has {len(files)} files, exceeding max {cap} "
            f"(limit is {cls.MAX_EXPECTED_FILES} files per batch, or up to "
            f"{cls.MAX_EXPECTED_FILES_WITH_CONFIG} when >= {cls.CONFIG_DOC_BONUS_MIN} entries "
            f"are .json/.md/.markdown config/doc files; found {cfg_count}). Fix: split into "
            "smaller cohesive batches (e.g. B1A and B1B of <= 4-6 expected_files each, pairing "
            "each lib class with its 1:1 TestClass) in your Turn-2 [SPRINT] manifest or via "
            '[SPRINT_UPDATE] {"op": "split_current", "current_batch": {"id": "B1A", '
            '"expected_files": [...]}, "insert_batches": [{"id": "B1B", ...}]}.'
        )

    @classmethod
    def _validate_sprint_expected_files(
        cls, paths: WorkspacePaths, raw_files: Any, context_label: str,
        allow_auto_split: bool = False
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Validate and normalize a non-empty expected_files list inside PROJECTS_ROOT."""
        if not isinstance(raw_files, list) or len(raw_files) == 0:
            return None, f"{context_label} 'expected_files' must be a non-empty list of workspace paths."
        normalized: List[str] = []
        for idx, item in enumerate(raw_files, 1):
            if not isinstance(item, str) or not item.strip():
                return None, f"{context_label} expected_files[{idx}] must be a non-empty string."
            target_p, p_err = paths.resolve_safe_file_target(item.strip())
            if p_err is not None or target_p is None:
                return None, f"Invalid path in {context_label} expected_files ({item!r}): {p_err}"
            norm_rel = paths.format_rel(target_p)
            if norm_rel not in normalized:
                normalized.append(norm_rel)
        if allow_auto_split:
            max_split = BatchEntropyCalibrator.MAX_AUTO_SPLIT_FILES
            if len(normalized) > max_split:
                return None, f"{context_label} 'expected_files' has {len(normalized)} files, exceeding max {max_split} for 0-token auto-split."
            return normalized, None
        cap_err = cls._check_expected_files_cap(normalized, context_label)
        return (None, cap_err) if cap_err is not None else (normalized, None)

    @classmethod
    def derive_test_mirror_path(cls, rel_path: str) -> Optional[str]:
        """Return 1:1 s/lib/tests/ TestClass mirror path for a workspace lib module, or None."""
        clean = str(rel_path or "").strip()
        while clean.startswith("./"):
            clean = clean[2:].strip()
        parts = clean.split("/")
        if len(parts) < 3 or parts[1] != "lib":
            return None
        m_leaf = re.match(r"^([A-Za-z0-9_]+)\.(py|js|mjs|cjs)$", parts[-1])
        if not m_leaf or m_leaf.group(1).startswith("Test"):
            return None
        return "/".join([parts[0], "tests", *parts[2:-1], f"Test{m_leaf.group(1)}.{m_leaf.group(2)}"])

    @classmethod
    def _validate_sprint_context_files(
        cls, paths: WorkspacePaths, raw_files: Any, context_label: str = "[SPRINT]"
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Validate and normalize optional context_files list inside PROJECTS_ROOT."""
        if raw_files is None:
            return [], None
        if not isinstance(raw_files, list):
            return None, f"{context_label} 'context_files' must be a list of workspace paths."
        normalized: List[str] = []
        for idx, item in enumerate(raw_files, 1):
            if not isinstance(item, str) or not item.strip():
                return None, f"{context_label} context_files[{idx}] must be a non-empty string."
            target_p, p_err = paths.resolve_safe_file_target(item.strip())
            if p_err is not None or target_p is None:
                return None, f"Invalid path in {context_label} context_files ({item!r}): {p_err}"
            norm_rel = paths.format_rel(target_p)
            if norm_rel not in normalized:
                normalized.append(norm_rel)
        return normalized, None

    @classmethod
    def _resolve_display_name(
        cls, raw_obj: Dict[str, Any], label: str, required: bool = True
    ) -> Tuple[Optional[str], bool, Optional[str]]:
        """Validate name and legacy title fields and return (display_name, has_name, err)."""
        if raw_obj.get("name") is not None and not isinstance(raw_obj.get("name"), str):
            return None, False, f"{label} 'name' must be a non-empty string."
        if raw_obj.get("title") is not None and not isinstance(raw_obj.get("title"), str):
            return None, False, f"{label} 'title' must be a non-empty string."
        raw_name = raw_obj["name"].strip() if isinstance(raw_obj.get("name"), str) else ""
        raw_title = raw_obj["title"].strip() if isinstance(raw_obj.get("title"), str) else ""
        if raw_obj.get("name") is not None and not raw_name and not raw_title:
            return None, False, f"{label} 'name' must be a non-empty string."
        if raw_obj.get("title") is not None and not raw_title and not raw_name:
            return None, False, f"{label} 'title' must be a non-empty string."
        display = raw_name or raw_title
        if required and not display:
            return None, False, f"{label} 'name' or 'title' must be a non-empty string."
        return display, bool(raw_name), None

    @classmethod
    def _validate_sprint_common_header(
        cls, paths: WorkspacePaths, parsed: Dict[str, Any], label: str,
        allow_legacy_sprint_id: bool = False, is_batch_manifest: bool = False
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate shared sprint_id, name/title, kind, hook, routing, projects, and actions."""
        raw_sid = parsed.get("sprint_id")
        sprint_id = raw_sid.strip() if isinstance(raw_sid, str) else ""
        if not cls.is_valid_sprint_id(sprint_id, allow_legacy=allow_legacy_sprint_id):
            cap = cls.LEGACY_MAX_SPRINT_ID_LEN if allow_legacy_sprint_id else cls.MAX_SPRINT_ID_LEN
            return None, f"{label} 'sprint_id' must match [A-Za-z0-9_.-]{{1,{cap}}} (got {raw_sid!r}; e.g. 'P1B' or '3C-R4')."
        display, _has_name, n_err = cls._resolve_display_name(parsed, label, required=True)
        if n_err is not None or display is None:
            return None, n_err
        arch, a_err = SprintArchetypeValidator.resolve_header_archetype(
            parsed, label, is_batch_manifest=is_batch_manifest
        )
        if a_err is not None or arch is None:
            return None, a_err
        projs, p_err = cls._validate_sprint_target_projects(parsed.get("target_projects"), label)
        if p_err is not None or projs is None:
            return None, p_err
        ctx_files, c_err = cls._validate_sprint_context_files(paths, parsed.get("context_files"), label)
        if c_err is not None or ctx_files is None:
            return None, c_err
        actions, m_err = cls.validate_manual_actions(parsed.get("manual_actions"), label, "manual_actions")
        if m_err is not None or actions is None:
            return None, m_err
        hdr: Dict[str, Any] = {
            "sprint_id": sprint_id, "name": display, "title": display,
            "kind": arch["kind"], "autonomy_mode": arch["autonomy_mode"],
            "data_only": arch["data_only"], "target_projects": projs,
            "max_discovery_turns": arch["max_discovery_turns"],
            "context_files": ctx_files, "manual_actions": actions,
        }
        for opt_key in ("post_batch_hook", "tier", "model"):
            if opt_key in arch:
                hdr[opt_key] = arch[opt_key]
        return hdr, None

    @classmethod
    def _validate_sprint_batch_spec(
        cls, paths: WorkspacePaths, raw_batch: Any, label: str, default_run_tests: bool = True,
        default_hook: Optional[str] = None, allow_auto_split: bool = False
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate a single BatchSpec object inside [SPRINT] or [SPRINT_UPDATE]."""
        if not isinstance(raw_batch, dict):
            return None, f"{label} must be a JSON object."
        raw_id = raw_batch.get("id")
        batch_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if not batch_id or not cls.BATCH_ID_RE.match(batch_id):
            return None, f"{label} 'id' must match [A-Za-z0-9_.-]{{1,24}} (got {raw_id!r})."
        b_lbl = f"{label} ({batch_id})"
        display, has_name, n_err = cls._resolve_display_name(raw_batch, b_lbl, required=True)
        if n_err is not None or display is None:
            return None, n_err
        gear, g_err = cls._normalize_sprint_gear(raw_batch.get("gear"), default_gear="MED")
        if g_err is not None or gear is None:
            return None, f"{b_lbl}: {g_err}"
        exp_files, f_err = cls._validate_sprint_expected_files(
            paths, raw_batch.get("expected_files"), b_lbl, allow_auto_split=allow_auto_split
        )
        if f_err is not None or exp_files is None:
            return None, f_err
        raw_prompt = raw_batch.get("prompt")
        prompt = raw_prompt.strip() if isinstance(raw_prompt, str) else ""
        if not prompt:
            return None, f"{b_lbl} must specify a non-empty 'prompt'."
        spec: Dict[str, Any] = {
            "id": batch_id, "title": display, "gear": gear, "expected_files": exp_files, "prompt": prompt,
            **({"name": display} if has_name else {}),
        }
        return SprintArchetypeValidator.apply_batch_archetype(
            raw_batch, spec, b_lbl, default_run_tests=default_run_tests, default_hook=default_hook, paths=paths
        )

    @classmethod
    def is_valid_sprint_id(cls, raw_sprint_id: Any, allow_legacy: bool = False) -> bool:
        """Return True when raw_sprint_id matches <=16-char Blueprint (or <=80-char legacy) cap."""
        if not isinstance(raw_sprint_id, str):
            return False
        pattern = cls.LEGACY_SPRINT_ID_RE if allow_legacy else cls.SPRINT_ID_RE
        return bool(pattern.match(raw_sprint_id.strip()))

    @classmethod
    def validate_sprint_seed_manifest(
        cls, paths: WorkspacePaths, validator: CodeValidator, raw_sprint_text: str,
        allow_legacy_sprint_id: bool = False
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate a Stage-0 batchless [SPRINT] discovery seed manifest."""
        if not raw_sprint_text.strip():
            return None, "Empty [SPRINT] seed manifest."
        parsed, j_err = validator.validate_json_block(raw_sprint_text)
        if j_err is not None:
            return None, f"Invalid JSON in [SPRINT] seed block: {j_err}"
        if not isinstance(parsed, dict):
            return None, "[SPRINT] seed payload must be a JSON object."
        if parsed.get("batches") is not None:
            if not isinstance(parsed["batches"], list) or len(parsed["batches"]) > 0:
                return None, "[SPRINT] seed must omit 'batches' or provide an empty 'batches' list."
        hdr, h_err = cls._validate_sprint_common_header(
            paths, parsed, "[SPRINT] seed", allow_legacy_sprint_id=allow_legacy_sprint_id,
            is_batch_manifest=False
        )
        if h_err is not None or hdr is None:
            return None, h_err
        raw_obj = parsed.get("prompt")
        if raw_obj is None:
            raw_obj = parsed.get("objective", parsed.get("goal", parsed.get("task_description")))
        prompt = raw_obj.strip() if isinstance(raw_obj, str) else ""
        if not prompt:
            return (
                None,
                "[SPRINT] seed must include a non-empty 'prompt' (or 'objective' / 'goal' / "
                "'task_description'), or non-empty 'batches'.",
            )
        gear, g_err = cls._normalize_sprint_gear(parsed.get("gear"), default_gear="HIGH")
        if g_err is not None or gear is None:
            return None, f"[SPRINT] seed: {g_err}"
        return {**hdr, "gear": gear, "prompt": prompt}, None

    @classmethod
    def validate_sprint_manifest(
        cls,
        paths: WorkspacePaths,
        validator: CodeValidator,
        raw_sprint_text: str,
        allow_legacy_sprint_id: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate a Turn-0 [SPRINT] ... [/SPRINT] JSON manifest."""
        if not raw_sprint_text.strip():
            return None, "Empty [SPRINT] manifest."
        parsed, j_err = validator.validate_json_block(raw_sprint_text)
        if j_err is not None:
            return None, f"Invalid JSON in [SPRINT] block: {j_err}"
        if not isinstance(parsed, dict):
            return None, "[SPRINT] payload must be a JSON object."
        hdr, h_err = cls._validate_sprint_common_header(
            paths, parsed, "[SPRINT]", allow_legacy_sprint_id=allow_legacy_sprint_id, is_batch_manifest=True
        )
        if h_err is not None or hdr is None:
            return None, h_err
        raw_batches = parsed.get("batches")
        if not isinstance(raw_batches, list) or len(raw_batches) == 0:
            return None, "[SPRINT] 'batches' must be a non-empty list."
        if len(raw_batches) > cls.MAX_SPRINT_BATCHES:
            return None, f"[SPRINT] 'batches' exceeds maximum of {cls.MAX_SPRINT_BATCHES}."

        def_tests, def_hook = hdr["kind"] != "corpus", hdr.get("post_batch_hook")
        batches: List[Dict[str, Any]] = []
        seen_ids_low: Set[str] = set()
        for idx, b_item in enumerate(raw_batches, 1):
            b_spec, b_err = cls._validate_sprint_batch_spec(
                paths, b_item, f"[SPRINT] batches[{idx}]",
                default_run_tests=def_tests, default_hook=def_hook, allow_auto_split=True,
            )
            if b_err is not None or b_spec is None:
                return None, b_err or "Invalid [SPRINT] batch."
            low_id = b_spec["id"].lower()
            if low_id in seen_ids_low:
                return None, f"[SPRINT] duplicate batch id {b_spec['id']!r}."
            seen_ids_low.add(low_id)
            batches.append(b_spec)
        split_batches, _did_split, s_err = BatchEntropyCalibrator.auto_split_batches(batches, paths=paths)
        if s_err is not None or split_batches is None:
            return None, s_err
        return {**hdr, "batches": split_batches}, None

    @classmethod
    def _validate_split_current_update(
        cls, paths: WorkspacePaths, parsed: Dict[str, Any], reason: str, append_actions: List[Dict[str, str]]
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate an idempotent split_current [SPRINT_UPDATE] payload and K-leaf caps."""
        raw_cur = parsed.get("current_batch")
        if not isinstance(raw_cur, dict):
            return None, "[SPRINT_UPDATE] split_current requires a 'current_batch' object."
        cur_id = raw_cur["id"].strip() if isinstance(raw_cur.get("id"), str) else ""
        if not cur_id or not cls.BATCH_ID_RE.match(cur_id):
            return None, f"[SPRINT_UPDATE] current_batch 'id' must match [A-Za-z0-9_.-]{{1,24}} (got {raw_cur.get('id')!r})."
        cur_lbl = f"[SPRINT_UPDATE] current_batch ({cur_id})"
        cur_disp, cur_has_name, cn_err = cls._resolve_display_name(raw_cur, cur_lbl, required=False)
        if cn_err is not None:
            return None, cn_err
        cur_files, cf_err = cls._validate_sprint_expected_files(
            paths, raw_cur.get("expected_files"), cur_lbl, allow_auto_split=True
        )
        if cf_err is not None or cur_files is None:
            return None, cf_err
        cur_in, cur_has_in, ci_err = SprintArchetypeValidator.validate_batch_input_files(raw_cur, cur_lbl, paths=paths)
        if ci_err is not None or cur_in is None:
            return None, ci_err
        cur_hook, hk_err = SprintArchetypeValidator.normalize_post_batch_hook(raw_cur.get("post_batch_hook"), cur_lbl)
        if hk_err is not None:
            return None, hk_err
        cur_patch: Dict[str, Any] = {"id": cur_id, "expected_files": cur_files}
        if cur_has_in:
            cur_patch["input_files"] = cur_in
        if cur_disp:
            cur_patch["title"] = cur_disp
            if cur_has_name:
                cur_patch["name"] = cur_disp
        if cur_hook is not None:
            cur_patch["post_batch_hook"] = cur_hook
        if raw_cur.get("gear") is not None and str(raw_cur.get("gear")).strip() != "":
            cur_gear, cg_err = cls._normalize_sprint_gear(raw_cur.get("gear"), default_gear=None)
            if cg_err is not None or cur_gear is None:
                return None, f"{cur_lbl}: {cg_err}"
            cur_patch["gear"] = cur_gear
        if raw_cur.get("run_tests") is not None:
            if not isinstance(raw_cur["run_tests"], bool):
                return None, "[SPRINT_UPDATE] current_batch 'run_tests' must be a boolean."
            cur_patch["run_tests"] = raw_cur["run_tests"]
        if raw_cur.get("prompt") is not None:
            if not isinstance(raw_cur["prompt"], str) or not raw_cur["prompt"].strip():
                return None, "[SPRINT_UPDATE] current_batch 'prompt' must be a non-empty string."
            cur_patch["prompt"] = raw_cur["prompt"].strip()
        cur_patch, cr_err = SprintArchetypeValidator.enrich_model_routing(raw_cur, cur_patch, cur_lbl)
        if cr_err is not None or cur_patch is None:
            return None, cr_err
        raw_ins = parsed.get("insert_batches")
        if not isinstance(raw_ins, list) or (len(raw_ins) == 0 and not parsed.get("selfMerged")):
            return None, "[SPRINT_UPDATE] split_current requires a non-empty 'insert_batches' list."
        insert_batches, ins_by_low, cur_low = [], {}, cur_id.lower()
        for idx, item in enumerate(raw_ins, 1):
            b_spec, b_err = cls._validate_sprint_batch_spec(
                paths, item, f"[SPRINT_UPDATE] insert_batches[{idx}]", allow_auto_split=True
            )
            if b_err is not None or b_spec is None:
                return None, b_err or "Invalid [SPRINT_UPDATE] insert batch."
            low_id = b_spec["id"].lower()
            if low_id == cur_low or low_id in ins_by_low:
                tgt = cur_patch if low_id == cur_low else ins_by_low[low_id]
                for rel_f in b_spec["expected_files"]:
                    if rel_f not in tgt["expected_files"]:
                        tgt["expected_files"].append(rel_f)
                SprintArchetypeValidator.merge_batch_input_files(tgt, b_spec.get("input_files") or [])
                keys = ("title", "name", "gear", "tier", "model", "run_tests", "post_batch_hook", "prompt") if low_id == cur_low else ("tier", "model", "post_batch_hook")
                for opt_k in keys:
                    if opt_k not in tgt and opt_k in b_spec:
                        tgt[opt_k] = b_spec[opt_k]
                continue
            ins_by_low[low_id] = b_spec
            insert_batches.append(b_spec)
        split_pair, did_split, sp_err = BatchEntropyCalibrator.auto_split_split_current(cur_patch, insert_batches)
        if sp_err is not None or split_pair is None:
            return None, sp_err
        cur_patch, insert_batches = split_pair
        k_count = 1 + len(insert_batches)
        if not did_split:
            k_ok, k_meta = BatchEntropyCalibrator.evaluate_split_current(
                paths, cur_patch["expected_files"], insert_batches, gear=str(cur_patch.get("gear") or "MED"), current_id=cur_id
            )
            if not k_ok:
                return None, str(k_meta.get("error") or "Degenerate 2-way split_current.")
            k_count = int(k_meta.get("k_leaf_count") or k_count)
        return {
            "op": "split_current", "reason": reason, "current_batch": cur_patch,
            "insert_batches": insert_batches, "k_leaf_count": k_count,
            **({"append_manual_actions": append_actions} if append_actions else {}),
        }, None

    @classmethod
    def validate_sprint_update(
        cls, paths: WorkspacePaths, validator: CodeValidator, raw_update_text: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate a dynamic [SPRINT_UPDATE] ... [/SPRINT_UPDATE] JSON directive."""
        if not raw_update_text.strip():
            return None, "Empty [SPRINT_UPDATE] directive."
        parsed, j_err = validator.validate_json_block(raw_update_text)
        if j_err is not None:
            return None, f"Invalid JSON in [SPRINT_UPDATE] block: {j_err}"
        if not isinstance(parsed, dict):
            return None, "[SPRINT_UPDATE] payload must be a JSON object."
        append_actions, act_err = cls.validate_manual_actions(
            parsed.get("append_manual_actions"), "[SPRINT_UPDATE]", "append_manual_actions"
        )
        if act_err is not None or append_actions is None:
            return None, act_err
        raw_op = parsed.get("op")
        op = str(raw_op or "").strip().lower() or ("append_manual_actions" if append_actions else "")
        if op not in cls.VALID_SPRINT_UPDATE_OPS:
            return (
                None,
                f"Invalid [SPRINT_UPDATE] op {raw_op!r}; expected "
                "split_current, insert_next, append, replace_remaining, or append_manual_actions.",
            )
        raw_reason = parsed.get("reason")
        if raw_reason is not None and not isinstance(raw_reason, str):
            return None, "[SPRINT_UPDATE] 'reason' must be a string."
        reason = (raw_reason or "").strip()
        if op == "append_manual_actions":
            if not append_actions:
                return None, "[SPRINT_UPDATE] append_manual_actions requires a non-empty 'append_manual_actions' list."
            return {"op": op, "reason": reason, "append_manual_actions": append_actions}, None
        if op == "split_current":
            return cls._validate_split_current_update(paths, parsed, reason, append_actions)
        raw_batches = parsed.get("batches")
        if not isinstance(raw_batches, list):
            return None, f"[SPRINT_UPDATE] {op} requires a 'batches' list."
        if op != "replace_remaining" and len(raw_batches) == 0:
            return None, f"[SPRINT_UPDATE] {op} requires at least 1 batch in 'batches'."
        upd_batches: List[Dict[str, Any]] = []
        seen_by_low: Dict[str, Dict[str, Any]] = {}
        for idx, item in enumerate(raw_batches, 1):
            b_spec, b_err = cls._validate_sprint_batch_spec(
                paths, item, f"[SPRINT_UPDATE] batches[{idx}]", allow_auto_split=True
            )
            if b_err is not None or b_spec is None:
                return None, b_err or "Invalid [SPRINT_UPDATE] batch."
            low_id = b_spec["id"].lower()
            if low_id in seen_by_low:
                for rel_f in b_spec["expected_files"]:
                    if rel_f not in seen_by_low[low_id]["expected_files"]:
                        seen_by_low[low_id]["expected_files"].append(rel_f)
                SprintArchetypeValidator.merge_batch_input_files(
                    seen_by_low[low_id], b_spec.get("input_files") or []
                )
                if "post_batch_hook" not in seen_by_low[low_id] and "post_batch_hook" in b_spec:
                    seen_by_low[low_id]["post_batch_hook"] = b_spec["post_batch_hook"]
                continue
            seen_by_low[low_id] = b_spec
            upd_batches.append(b_spec)
        split_upd, _did_split, sp_err = BatchEntropyCalibrator.auto_split_batches(
            upd_batches, label_prefix="[SPRINT_UPDATE] batches"
        )
        if sp_err is not None or split_upd is None:
            return None, sp_err
        return {
            "op": op, "reason": reason, "batches": split_upd,
            **({"append_manual_actions": append_actions} if append_actions else {}),
        }, None

    @staticmethod
    def is_batchless_sprint_object(raw_obj: Any) -> bool:
        """Return True if raw_obj is a dict whose 'batches' field is absent, None, or []."""
        return CaptureLaunchAndDownloadHelper.is_batchless_sprint_object(raw_obj)

    @classmethod
    def parse_sprint_launch_text(
        cls, parser: Any, raw_text: str
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
        """Parse a --sprint file payload into ('seed'|'manifest', payload, err)."""
        return CaptureLaunchAndDownloadHelper.parse_sprint_launch_text(
            parser, raw_text, cls.validate_sprint_seed_manifest, cls.validate_sprint_manifest
        )

    @staticmethod
    def write_pending_sprint_launch(
        paths: WorkspacePaths, kind: str, payload: Dict[str, Any], source_file: str = "cli"
    ) -> Dict[str, Any]:
        """Atomically write tasks/data/pending_sprint_launch.json and return record."""
        return CaptureLaunchAndDownloadHelper.write_pending_sprint_launch(
            paths, kind, payload, source_file
        )

    @classmethod
    def is_candidate_download(cls, filename: str) -> bool:
        """Return True if filename matches Gemini's one-click code download naming."""
        return CaptureLaunchAndDownloadHelper.is_candidate_download(filename)

    @classmethod
    def find_newest_download(
        cls, downloads_dir: Path, watermark_mtime: float = 0.0, max_age_hours: float = 168.0
    ) -> Optional[Path]:
        """Locate newest unprocessed Gemini download file newer than watermark_mtime."""
        return CaptureLaunchAndDownloadHelper.find_newest_download(
            downloads_dir, watermark_mtime=watermark_mtime, max_age_hours=max_age_hours
        )
