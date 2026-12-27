"""Declarative 3-tier Quick-Seed catalog, optional-file guard, and prompt hydrator."""

import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core.workspace.PromptLoader import PromptLoader  # noqa: E402
from mxy.tasks.ProjectBundler import ProjectBundler  # noqa: E402
from mxy.tasks.SprintAuditSeedBuilder import SprintAuditSeedBuilder  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class ChatPresetCatalog(
    metaclass=type(
        "_PresetCatalogMeta",
        (type,),
        {
            "__setattr__": lambda cls, k, v: type.__setattr__(
                cls,
                k,
                tuple([*v, *(t for t in ("rfq", "version") if t not in v)])
                if k == "VALID_TIERS" and isinstance(v, tuple)
                else v,
            )
        },
    )
):
    """Resolves Quick-Seed project tiers, version preflights, and workflows."""

    PRESETS_REL_PATH = "config/presets/chat_presets.json"
    VALID_TIERS = ("baseline", "dev", "comprehensive", "rfq", "version")
    VALID_GEARS = ("HIGH", "MED", "LOW", "NONE")
    DEFAULT_PROFILE = "gemini_web"
    TOKEN_LATEST = "[LATEST]"
    VERSION_PROMPT_FILE = "seed_update_version.md"
    AUDIT_SUFFIX_RE = re.compile(
        r"^\s*<!--\s*===\s*AUDIT_SUFFIX\s*===\s*-->\s*$", re.MULTILINE
    )
    LEADING_GEAR_RE = re.compile(
        r"^(\s*\[(?:HIGH|MED|LOW|NONE)\]\s*)", re.IGNORECASE
    )
    CORE_VER_RE = re.compile(r"_v(\d+)\.(?:md|json)$", re.IGNORECASE)
    RECON_SEED_PACK_MAX_BYTES = 122880
    INTERFACE_DOC_RE = re.compile(r"^([A-Za-z0-9_.-]+)/docs/INTERFACE\.md$")

    @staticmethod
    def _is_recon_or_baseline_preset(preset: Mapping[str, Any]) -> bool:
        """Return True when preset targets a baseline or Recon seed pack."""
        tier = str(preset.get("tier") or "").strip().lower()
        pid = str(preset.get("id") or "").strip().lower()
        pack_name = str(preset.get("pack_name") or "").strip().lower()
        return tier == "baseline" or "recon" in pid or "recon" in pack_name

    def __init__(
        self, paths: WorkspacePaths, config_path: Optional[Path] = None
    ) -> None:
        """Bind WorkspacePaths, ProjectBundler, PromptLoader, and config path."""
        self.paths: WorkspacePaths = paths
        self.projects_root: Path = paths.projects_root
        self.config_path: Path = (
            Path(config_path).expanduser().resolve()
            if config_path is not None
            else (self.projects_root / self.PRESETS_REL_PATH).resolve()
        )
        self.bundler: ProjectBundler = ProjectBundler(self.projects_root)
        self.prompt_loader: PromptLoader = PromptLoader(
            projects_root=self.projects_root, prompts_dir=paths.prompts_dir
        )

    @classmethod
    def _version_tier_template(cls) -> Dict[str, Any]:
        """Return built-in Update Version tier template via SprintAuditSeedBuilder."""
        return SprintAuditSeedBuilder.version_tier_template(cls.VERSION_PROMPT_FILE)

    @classmethod
    def _default_fallback_config(cls) -> Dict[str, Any]:
        """Return minimal fallback Quick-Seed config via SprintAuditSeedBuilder."""
        return SprintAuditSeedBuilder.default_fallback_config(
            cls.VALID_TIERS, cls.VERSION_PROMPT_FILE
        )

    def load_config(self) -> Dict[str, Any]:
        """Load config/presets/chat_presets.json and merge built-in tiers/workflows."""
        if not self.config_path.is_file():
            return self._default_fallback_config()
        parsed = json.loads(self.config_path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("chat_presets.json root must be a JSON object.")
        tpls = parsed.get("tier_templates")
        if not isinstance(tpls, dict):
            raise ValueError("chat_presets.json requires a 'tier_templates' object.")
        if "version" not in tpls:
            tpls["version"] = self._version_tier_template()
        raw_tiers = list(parsed.get("tiers") or [])
        for tier in self.VALID_TIERS:
            if tier not in raw_tiers:
                raw_tiers.append(tier)
        parsed["tiers"] = raw_tiers
        SprintAuditSeedBuilder.ensure_workflow_list(parsed, self.projects_root)
        return parsed

    def _build_all_preset_defs(self, cfg: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """Materialize project tier presets and domain workflow presets."""
        projects = WorkspacePaths.discover_formal_projects(self.projects_root)
        tier_tpls = cfg.get("tier_templates") or {}
        overrides_map = cfg.get("project_overrides") or {}
        has_ver_prompt = (self.projects_root / "config" / "prompts" / self.VERSION_PROMPT_FILE).is_file()
        defs: List[Dict[str, Any]] = []

        for proj in projects:
            proj_ov = overrides_map.get(proj) if isinstance(overrides_map, dict) else None
            has_rfq = (self.projects_root / proj / "data" / "mail" / "rfq_config.json").is_file()
            has_ver_ctx = (
                has_ver_prompt
                or (self.projects_root / proj / "project.json").is_file()
                or (self.projects_root / proj / "docs" / "CHANGELOG.md").is_file()
            )
            for tier in self.VALID_TIERS:
                tpl = tier_tpls.get(tier)
                if not isinstance(tpl, dict):
                    continue
                t_ov = proj_ov.get(tier) if isinstance(proj_ov, dict) else None
                if (tier == "rfq" and not isinstance(t_ov, dict) and not has_rfq) or (
                    tier == "version" and not isinstance(t_ov, dict) and not has_ver_ctx
                ):
                    continue
                excl = [
                    str(x).replace("{PROJECT}", proj)
                    for x in [*(tpl.get("exclude_files") or []), *((t_ov or {}).get("exclude_files") or [])]
                ]
                excl_set = set(excl)
                raw_req = (t_ov.get("files") if isinstance(t_ov, dict) and "files" in t_ov else None) or tpl.get("files") or []
                req_files = [s for f in raw_req for s in (str(f).replace("{PROJECT}", proj),) if s not in excl_set]
                opt_files: List[str] = []
                for raw_o in [*(tpl.get("optional_files") or []), *((t_ov or {}).get("optional_files") or [])]:
                    sub_o = str(raw_o).replace("{PROJECT}", proj)
                    if sub_o not in opt_files and sub_o not in req_files and sub_o not in excl_set:
                        opt_files.append(sub_o)
                suffix = str((t_ov or {}).get("label_suffix") or tpl.get("label_suffix") or tier.capitalize())
                defs.append({
                    "id": f"{proj}:{tier}", "project": proj, "tier": tier, "category": "project",
                    "label": f"{proj} — {suffix}",
                    "gear": str((t_ov or {}).get("gear") or tpl.get("gear") or "HIGH").upper(),
                    "default_mode": str(tpl.get("default_mode") or "auto"),
                    "pack_name": f"seed_{proj}_{tier}_pack.txt",
                    "files": req_files, "optional_files": opt_files, "exclude_files": excl,
                    "prompt_file": (t_ov or {}).get("prompt_file") or tpl.get("prompt_file"),
                    "base_prompt": str((t_ov or {}).get("base_prompt") or tpl.get("base_prompt") or ""),
                    "audit_suffix": str((t_ov or {}).get("audit_suffix") or tpl.get("audit_suffix") or ""),
                })

        for wf in cfg.get("workflow_presets") or []:
            if not isinstance(wf, dict) or not str(wf.get("id") or "").strip():
                continue
            wf_id, wf_proj = str(wf["id"]).strip(), str(wf.get("project") or "hcip").strip()
            wf_tier = str(wf.get("tier") or "dev").strip().lower()
            wf_excl = [str(x) for x in (wf.get("exclude_files") or [])]
            wf_excl_set = set(wf_excl)
            defs.append({
                "id": wf_id, "project": wf_proj,
                "tier": wf_tier if wf_tier in self.VALID_TIERS else "dev",
                "category": str(wf.get("category") or "workflow"),
                "label": str(wf.get("label") or wf_id),
                "gear": str(wf.get("gear") or "HIGH").upper(),
                "default_mode": str(wf.get("default_mode") or "auto"),
                "pack_name": str(wf.get("pack_name") or f"seed_{wf_id}_pack.txt"),
                "files": [str(x) for x in (wf.get("files") or []) if str(x) not in wf_excl_set],
                "optional_files": [str(x) for x in (wf.get("optional_files") or []) if str(x) not in wf_excl_set],
                "exclude_files": wf_excl,
                "prompt_file": wf.get("prompt_file"),
                "base_prompt": str(wf.get("base_prompt") or ""),
                "audit_suffix": str(wf.get("audit_suffix") or ""),
            })
        return defs

    def _match_latest_in_dir(
        self, parent_dir: Path, leaf_pattern: str, min_ver: int = 1
    ) -> Tuple[Optional[Path], Optional[int]]:
        """Resolve a leaf filename containing [LATEST] by version or date span."""
        if not parent_dir.is_dir() or self.TOKEN_LATEST not in leaf_pattern:
            return None, None
        parts = [re.escape(seg) for seg in leaf_pattern.split(self.TOKEN_LATEST)]
        int_re = re.compile("^" + r"(\d+)".join(parts) + "$", re.IGNORECASE)
        span_re = re.compile("^" + r"(\d{8}_to_\d{8}|\d{8})".join(parts) + "$", re.IGNORECASE)
        int_matches: List[Tuple[int, str, Path]] = []
        span_matches: List[Tuple[str, Path]] = []
        for child in parent_dir.iterdir():
            if not child.is_file() or child.name.endswith((".bak", ".tmp", ".done")):
                continue
            m_int = int_re.match(child.name)
            if m_int:
                if int(m_int.group(1)) >= min_ver:
                    int_matches.append((int(m_int.group(1)), child.name, child))
                continue
            m_span = span_re.match(child.name)
            if m_span:
                span_matches.append((m_span.group(1), child))
        if int_matches:
            int_matches.sort(key=lambda x: (x[0], x[1]), reverse=True)
            return int_matches[0][2], int_matches[0][0]
        if span_matches:
            span_matches.sort(key=lambda x: x[0], reverse=True)
            return span_matches[0][1], None
        return None, None

    def _resolve_single_token(
        self, raw_tok: str, profile_id: Optional[str], min_ver: int = 1
    ) -> Tuple[Optional[str], int, Optional[int]]:
        """Resolve one file or shorthand token into (rel_token, bytes, ver)."""
        tok = str(raw_tok or "").strip()
        if not tok:
            return None, 0, None
        if "{PROFILE}" in tok:
            if not profile_id or profile_id == "none":
                return None, 0, None
            tok = tok.replace("{PROFILE}", profile_id)
        if tok.startswith("@"):
            expanded_rel, sh_proj, sh_err = self.paths.expand_attach_shorthand(tok)
            if sh_err is not None or expanded_rel is None:
                return None, 0, None
            low = tok.lower()
            if low.startswith("@data:") and sh_proj:
                d_files = self.bundler.collect_project_data_files(sh_proj)
                return (tok, sum(p.stat().st_size for p in d_files if p.is_file()), None) if d_files else (None, 0, None)
            if (low.startswith("@bundle:") or low.startswith("@bundle_all:")) and sh_proj:
                b_path = self.projects_root / expanded_rel
                if b_path.is_file():
                    return tok, b_path.stat().st_size, None
                s_files = self.bundler.collect_project_files(sh_proj, include_tests=low.startswith("@bundle_all:"))
                return (tok, sum(p.stat().st_size for p in s_files if p.is_file()), None) if s_files else (None, 0, None)
            abs_sh = self.projects_root / expanded_rel
            return (tok, abs_sh.stat().st_size, None) if abs_sh.is_file() else (None, 0, None)
        if self.TOKEN_LATEST in tok:
            rel_p = Path(tok)
            parent_abs, p_err = self.paths.resolve_safe_file_target((rel_p.parent / "placeholder.txt").as_posix())
            if p_err is not None or parent_abs is None:
                return None, 0, None
            matched_p, ver = self._match_latest_in_dir(parent_abs.parent, rel_p.name, min_ver=min_ver)
            return (self.paths.format_rel(matched_p), matched_p.stat().st_size, ver) if matched_p else (None, 0, None)
        if tok in ("WORKSPACE_INTERFACE.md", "WORKSPACE_INVENTORY.md", "WORKSPACE_CLI.md"):
            idx_p = self.projects_root / tok
            return tok, (idx_p.stat().st_size if idx_p.is_file() else 65536), None
        target_p, err = self.paths.resolve_safe_file_target(tok)
        if err is not None or target_p is None or not target_p.is_file():
            return None, 0, None
        m_v = self.CORE_VER_RE.search(target_p.name)
        det_v = int(m_v.group(1)) if m_v and "addendum" not in target_p.name.lower() else None
        return self.paths.format_rel(target_p), target_p.stat().st_size, det_v

    def _demote_overflow_inventories(
        self,
        cand_items: List[str],
        cand_sub: List[str],
        sizes: Dict[str, int],
        eff_prof: Optional[str],
        max_bytes: int,
    ) -> List[str]:
        """Downgrade or drop secondary INVENTORY.md routers when over max_bytes."""
        if sum(sizes.get(t, 0) for t in cand_items) <= max_bytes:
            return cand_items
        inv_tokens = [t for t in cand_items if t.endswith("/docs/INVENTORY.md")]
        ordered = sorted(
            inv_tokens,
            key=lambda t: (
                0 if t == "core/docs/INVENTORY.md" else 1,
                sizes.get(t, 0),
            ),
        )
        for inv_tok in ordered:
            if sum(sizes.get(t, 0) for t in cand_items) <= max_bytes:
                break
            proj_p = inv_tok[: -len("/docs/INVENTORY.md")]
            ag_tok, ag_sz, _ = self._resolve_single_token(
                f"{proj_p}/docs/AGENTS.md", eff_prof
            )
            if ag_tok and 0 < ag_sz < sizes.get(inv_tok, 0) and ag_tok not in cand_items:
                cand_items[cand_items.index(inv_tok)] = ag_tok
                sizes[ag_tok] = ag_sz
                if inv_tok not in cand_sub:
                    cand_sub.append(inv_tok)
            elif len([t for t in cand_items if t.endswith("/docs/INVENTORY.md")]) > 1:
                cand_items = [t for t in cand_items if t != inv_tok]
                if inv_tok not in cand_sub:
                    cand_sub.append(inv_tok)
        return cand_items

    def cap_recon_seed_files(
        self,
        resolved_files: Sequence[str],
        profile: Optional[str] = None,
        max_bytes: int = RECON_SEED_PACK_MAX_BYTES,
        exclude_files: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Cap Recon or baseline seed files at max_bytes via router indexes."""
        eff_prof = self.DEFAULT_PROFILE if profile is None else (str(profile).strip().lower() or None)
        excl_set = {str(x).strip() for x in (exclude_files or ()) if str(x).strip()}
        items: List[str] = []
        sizes: Dict[str, int] = {}
        for raw_f in resolved_files:
            r_tok, b_sz, _ = self._resolve_single_token(raw_f, eff_prof)
            tok = r_tok or str(raw_f).strip()
            if tok and tok not in sizes and tok not in excl_set:
                items.append(tok)
                sizes[tok] = b_sz
        orig_total = sum(sizes[t] for t in items)
        if orig_total <= max_bytes:
            return {"resolved_files": items, "estimated_bytes": orig_total, "substituted_interfaces": []}

        cand_items, cand_sub = list(items), []
        if any(self.INTERFACE_DOC_RE.match(t) for t in items):
            ws_tok, ws_sz, _ = (
                (None, 0, None)
                if "WORKSPACE_INTERFACE.md" in excl_set
                else self._resolve_single_token("WORKSPACE_INTERFACE.md", eff_prof)
            )
            cand_items = []
            inserted_ws = ws_tok in sizes if ws_tok else True
            for tok in items:
                m_if = self.INTERFACE_DOC_RE.match(tok)
                if not m_if:
                    cand_items.append(tok)
                    continue
                cand_sub.append(tok)
                if ws_tok and not inserted_ws:
                    cand_items.append(ws_tok)
                    sizes[ws_tok] = ws_sz
                    inserted_ws = True
                inv_tok, inv_sz, _ = self._resolve_single_token(f"{m_if.group(1)}/docs/INVENTORY.md", eff_prof)
                if inv_tok and inv_tok not in cand_items and inv_tok not in items:
                    cand_items.append(inv_tok)
                    sizes[inv_tok] = inv_sz
            for drop_tok in ("WORKSPACE_INVENTORY.md", "WORKSPACE_INTERFACE.md"):
                if sum(sizes.get(t, 0) for t in cand_items) > max_bytes and drop_tok in cand_items and any(
                    t.endswith("/docs/INVENTORY.md") for t in cand_items
                ):
                    cand_items = [t for t in cand_items if t != drop_tok]
                    if drop_tok not in cand_sub:
                        cand_sub.append(drop_tok)

        demote_suffixes = (
            "/docs/DECISIONS.md",
            "/docs/DESIGN.md",
            "/docs/IMPLEMENTATION.md",
            "/docs/ROADMAP.md",
            "/docs/INVENTORY.md",
        )
        for suffix in demote_suffixes:
            for d_tok in sorted((t for t in cand_items if t.endswith(suffix)), key=lambda t: sizes.get(t, 0), reverse=True):
                if sum(sizes.get(t, 0) for t in cand_items) <= max_bytes:
                    break
                proj_p = d_tok[: -len(suffix)]
                has_fallback = f"{proj_p}/docs/AGENTS.md" in cand_items or (
                    suffix != "/docs/INVENTORY.md" and f"{proj_p}/docs/INVENTORY.md" in cand_items
                )
                if has_fallback:
                    cand_items = [t for t in cand_items if t != d_tok]
                    if d_tok not in cand_sub:
                        cand_sub.append(d_tok)

        cand_items = self._demote_overflow_inventories(
            cand_items, cand_sub, sizes, eff_prof, max_bytes
        )
        cand_total = sum(sizes.get(t, 0) for t in cand_items)
        if cand_total >= orig_total:
            return {"resolved_files": items, "estimated_bytes": orig_total, "substituted_interfaces": []}
        return {"resolved_files": cand_items, "estimated_bytes": cand_total, "substituted_interfaces": cand_sub}

    def _stage_version_preflight(self, project: str) -> Optional[Tuple[str, int]]:
        """Stage live ProjectVersionManager preflight report into packs_dir."""
        from mxy.core import workspace

        mgr = workspace.ProjectVersionManager(projects_root=self.projects_root)
        staged = mgr.stage_preflight_report(project, out_dir=self.paths.packs_dir)
        abs_p = Path(staged["abs_path"])
        if not abs_p.is_file():
            return None
        return self.paths.format_rel(abs_p), abs_p.stat().st_size

    def _apply_dynamic_preset_staging(
        self,
        preset: Mapping[str, Any],
        resolved: List[str],
        total_bytes: int,
        stage_dynamic: bool,
    ) -> Tuple[int, Optional[str]]:
        """Attach dynamic version preflight or <=120 KB sprint audit delta pack."""
        dynamic_prompt: Optional[str] = None
        if str(preset.get("tier") or "").strip().lower() == "version":
            proj_slug = str(preset.get("project") or "").strip()
            if proj_slug and (self.projects_root / proj_slug).is_dir():
                if stage_dynamic:
                    staged_pair = self._stage_version_preflight(proj_slug)
                    if staged_pair and staged_pair[0] not in resolved:
                        resolved.append(staged_pair[0])
                        total_bytes += staged_pair[1]
                else:
                    cached_p = self.paths.packs_dir / f"version_preflight_{proj_slug}.md"
                    if cached_p.is_file():
                        c_rel = self.paths.format_rel(cached_p)
                        if c_rel not in resolved:
                            resolved.append(c_rel)
                            total_bytes += cached_p.stat().st_size
                    else:
                        total_bytes += 1024
        if str(preset.get("id") or "").strip() == SprintAuditSeedBuilder.PRESET_ID:
            if stage_dynamic:
                staged_audit = SprintAuditSeedBuilder.stage_delta_bundle(
                    self.paths, overhead_bytes=total_bytes
                )
                if staged_audit:
                    d_rel = staged_audit["delta_rel_path"]
                    if d_rel not in resolved:
                        resolved.append(d_rel)
                        total_bytes += int(staged_audit["delta_bytes"])
                    dynamic_prompt = staged_audit.get("reducer_prompt") or None
            else:
                p_rel, p_bytes = SprintAuditSeedBuilder.peek_delta_bundle(self.paths)
                if p_rel and p_rel not in resolved:
                    resolved.append(p_rel)
                total_bytes += p_bytes
        return total_bytes, dynamic_prompt

    def resolve_preset_files(
        self,
        preset: Mapping[str, Any],
        profile: Optional[str] = None,
        stage_dynamic: bool = False,
    ) -> Dict[str, Any]:
        """Resolve required, optional, and dynamic version/audit bundle files."""
        eff_prof = self.DEFAULT_PROFILE if profile is None else (str(profile).strip().lower() or None)
        if eff_prof and eff_prof != "none":
            if not (self.projects_root / "config" / "prompts" / "profiles" / f"{eff_prof}.md").is_file():
                eff_prof = None

        excl_set = {str(x).strip() for x in (preset.get("exclude_files") or ()) if str(x).strip()}
        resolved, missing_required, skipped_optional = [], [], []
        total_bytes = 0
        core_vers: List[int] = []

        for spec_group in preset.get("files") or []:
            cands = [c.strip() for c in str(spec_group).split("|") if c.strip() and c.strip() not in excl_set]
            if not cands:
                continue
            if len(cands) == 1 and "{PROFILE}" in cands[0] and not eff_prof:
                skipped_optional.append(str(spec_group))
                continue
            matched_tok, matched_bytes = None, 0
            for cand in cands:
                r_tok, b_sz, det_v = self._resolve_single_token(cand, eff_prof, min_ver=1)
                if r_tok is not None and r_tok not in excl_set:
                    matched_tok, matched_bytes = r_tok, b_sz
                    if det_v and "addendum" not in r_tok.lower():
                        core_vers.append(det_v)
                    break
            if matched_tok is not None:
                if matched_tok not in resolved:
                    resolved.append(matched_tok)
                    total_bytes += matched_bytes
            else:
                missing_required.append(str(spec_group))

        min_add_ver = max(core_vers) if core_vers else 1
        for opt_group in preset.get("optional_files") or []:
            cands = [c.strip() for c in str(opt_group).split("|") if c.strip() and c.strip() not in excl_set]
            if not cands:
                continue
            matched_opt, matched_opt_bytes = None, 0
            for cand in cands:
                req_ver = min_add_ver if ("addendum" in cand.lower() and self.TOKEN_LATEST in cand) else 1
                r_tok, b_sz, det_v = self._resolve_single_token(cand, eff_prof, min_ver=req_ver)
                if r_tok is not None and r_tok not in excl_set:
                    matched_opt, matched_opt_bytes = r_tok, b_sz
                    if det_v and "addendum" not in r_tok.lower():
                        core_vers.append(det_v)
                        min_add_ver = max(core_vers)
                    break
            if matched_opt is not None:
                if matched_opt not in resolved:
                    resolved.append(matched_opt)
                    total_bytes += matched_opt_bytes
            else:
                skipped_optional.append(str(opt_group))

        total_bytes, dyn_prompt = self._apply_dynamic_preset_staging(
            preset, resolved, total_bytes, stage_dynamic
        )
        if self._is_recon_or_baseline_preset(preset) and total_bytes > self.RECON_SEED_PACK_MAX_BYTES:
            capped = self.cap_recon_seed_files(resolved, profile=eff_prof, exclude_files=sorted(excl_set))
            resolved, total_bytes = capped["resolved_files"], capped["estimated_bytes"]
            for demoted in capped["substituted_interfaces"]:
                if demoted not in skipped_optional:
                    skipped_optional.append(demoted)

        return {
            "ok": len(missing_required) == 0 and len(resolved) > 0,
            "profile": eff_prof,
            "resolved_files": resolved,
            "missing_required": missing_required,
            "skipped_optional": skipped_optional,
            "estimated_bytes": total_bytes,
            "estimated_tokens": int(math.ceil(total_bytes / 3.7)),
            "dynamic_base_prompt": dyn_prompt,
        }

    def compose_preset_prompt(
        self,
        preset: Mapping[str, Any],
        gear: Optional[str] = None,
        include_audit_suffix: bool = True,
        steering_note: str = "",
    ) -> str:
        """Hydrate a preset prompt with optional audit suffix and steering."""
        raw_gear = str(gear or preset.get("gear") or "HIGH").strip().upper()
        eff_gear = raw_gear if raw_gear in self.VALID_GEARS else "HIGH"
        proj = str(preset.get("project") or "workspace")
        tier = str(preset.get("tier") or "dev")
        tick = chr(96)
        vars_map = {
            "FIVE_TICKS": tick * 5, "FOUR_TICKS": tick * 4, "THREE_TICKS": tick * 3,
            "PROJECT": proj, "PROJECT_NAME": proj, "PROJECT_UPPER": proj.upper(),
            "TIER": tier.upper(), "GEAR": eff_gear if eff_gear != "NONE" else "HIGH",
        }
        prompt_file = preset.get("prompt_file")
        used_prompt_file = False
        if isinstance(prompt_file, str) and prompt_file.strip():
            try:
                expanded = self.prompt_loader.read_prompt_template(prompt_file.strip(), strict=True)
                parts = self.AUDIT_SUFFIX_RE.split(expanded)
                base_part = PromptLoader.hydrate_template(parts[0].strip(), vars_map)
                audit_part = (
                    PromptLoader.hydrate_template("\n\n".join(parts[1:]).strip(), vars_map)
                    if len(parts) > 1 else ""
                )
                used_prompt_file = True
            except FileNotFoundError:
                if not str(preset.get("base_prompt") or "").strip():
                    raise

        if not used_prompt_file:
            rep = (("{PROJECT}", proj), ("{PROJECT_UPPER}", proj.upper()), ("{TIER}", tier), ("{GEAR}", vars_map["GEAR"]))
            raw_base, raw_audit = str(preset.get("base_prompt") or ""), str(preset.get("audit_suffix") or "")
            for k, v in rep:
                raw_base, raw_audit = raw_base.replace(k, v), raw_audit.replace(k, v)
            base_part = PromptLoader.hydrate_template(self.prompt_loader.expand_snippets(raw_base), vars_map).strip()
            audit_part = PromptLoader.hydrate_template(self.prompt_loader.expand_snippets(raw_audit), vars_map).strip()

        clean_note = str(steering_note or "").strip()
        if include_audit_suffix:
            composed = f"{base_part}\n\n{audit_part}" if audit_part else base_part
            if clean_note:
                composed = self._inject_steering(composed, clean_note)
        else:
            composed = f"{base_part}\n\n### IMMEDIATE TASK:\n{clean_note}" if clean_note else base_part

        composed = self.LEADING_GEAR_RE.sub("", composed).lstrip()
        if eff_gear != "NONE":
            composed = f"[{eff_gear}]\n\n{composed}"
        return composed.rstrip() + "\n"

    @classmethod
    def _inject_steering(cls, prompt_text: str, note: str) -> str:
        """Splice an operator steering note below any leading gear header."""
        m = cls.LEADING_GEAR_RE.match(prompt_text)
        block = f"### SESSION FOCUS & STEERING NOTE:\n{note}"
        if m:
            return f"{m.group(1).strip()}\n\n{block}\n\n{prompt_text[m.end():].lstrip()}"
        return f"{block}\n\n{prompt_text}"

    def get_preset(
        self,
        preset_id: Optional[str] = None,
        project: Optional[str] = None,
        tier: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Look up a single preset definition by preset_id or (project, tier)."""
        all_defs = self._build_all_preset_defs(self.load_config())
        clean_id = str(preset_id or "").strip()
        target_id = clean_id or f"{str(project or '').strip()}:{str(tier or 'dev').strip().lower()}"
        for item in all_defs:
            if item["id"] == target_id:
                return item
        return None

    def list_presets(
        self,
        project: Optional[str] = None,
        tier: Optional[str] = None,
        profile: Optional[str] = None,
    ) -> Dict[str, Any]:
        """List available presets with resolved file counts and token estimates."""
        cfg = self.load_config()
        eff_prof = profile or str(cfg.get("default_profile") or self.DEFAULT_PROFILE)
        proj_filter = str(project or "").strip() or None
        tier_filter = str(tier or "").strip().lower() or None
        summaries: List[Dict[str, Any]] = []
        for p_def in self._build_all_preset_defs(cfg):
            if (proj_filter and p_def["project"] != proj_filter) or (
                tier_filter and p_def["tier"] != tier_filter
            ):
                continue
            res = self.resolve_preset_files(p_def, profile=eff_prof, stage_dynamic=False)
            summaries.append({
                "id": p_def["id"], "project": p_def["project"], "tier": p_def["tier"],
                "category": p_def["category"], "label": p_def["label"], "gear": p_def["gear"],
                "default_mode": p_def["default_mode"], "pack_name": p_def["pack_name"],
                "ready": res["ok"], "resolved_files": res["resolved_files"],
                "missing_required": res["missing_required"], "skipped_optional": res["skipped_optional"],
                "estimated_bytes": res["estimated_bytes"], "estimated_tokens": res["estimated_tokens"],
            })
        return {
            "ok": True,
            "schema_version": int(cfg.get("schema_version") or 1),
            "default_profile": eff_prof,
            "tiers": list(self.VALID_TIERS),
            "projects": WorkspacePaths.discover_formal_projects(self.projects_root),
            "presets": summaries,
        }

    def seed_preset(
        self,
        pack_fn: Callable[..., Tuple[int, Dict[str, Any]]],
        preset_id: Optional[str] = None,
        project: Optional[str] = None,
        tier: Optional[str] = None,
        profile: Optional[str] = None,
        mode: Optional[str] = None,
        pack_name: Optional[str] = None,
        gear: Optional[str] = None,
        include_audit_suffix: bool = True,
        steering_note: str = "",
    ) -> Tuple[int, Dict[str, Any]]:
        """Resolve preset files, pack via pack_fn, and return hydrated payload."""
        if tier is not None and str(tier).strip() and str(tier).strip().lower() not in self.VALID_TIERS:
            allowed = ", ".join(self.VALID_TIERS)
            return 400, {"ok": False, "error": f"Invalid preset tier {tier!r}; expected {allowed}."}
        p_def = self.get_preset(preset_id=preset_id, project=project, tier=tier)
        if p_def is None:
            ident = preset_id or f"{project}:{tier or 'dev'}"
            return 404, {"ok": False, "error": f"Unknown Quick-Seed preset: {ident!r}"}

        res = self.resolve_preset_files(p_def, profile=profile, stage_dynamic=True)
        if not res["ok"]:
            miss = ", ".join(res["missing_required"]) or "zero files resolved"
            return 400, {
                "ok": False,
                "error": f"Preset {p_def['id']} missing required file(s): {miss}",
                "missing_required": res["missing_required"],
            }
        prompt_def = (
            {**p_def, "base_prompt": str(res["dynamic_base_prompt"])}
            if res.get("dynamic_base_prompt")
            else p_def
        )
        try:
            prompt_text = self.compose_preset_prompt(
                prompt_def,
                gear=gear,
                include_audit_suffix=bool(include_audit_suffix),
                steering_note=steering_note,
            )
        except (FileNotFoundError, ValueError) as exc:
            return 400, {"ok": False, "error": str(exc)}

        eff_mode = str(mode or p_def.get("default_mode") or "auto").strip().lower()
        eff_pack_name = str(pack_name or p_def.get("pack_name") or "seed_pack.txt").strip()
        pack_status, pack_body = pack_fn(
            self.paths, res["resolved_files"], mode=eff_mode, pack_name=eff_pack_name
        )
        if pack_status != 200 or not pack_body.get("ok"):
            return pack_status, pack_body

        eff_gear = str(gear or p_def.get("gear") or "HIGH").strip().upper()
        if eff_gear not in self.VALID_GEARS:
            eff_gear = "HIGH"
        prompt_tok = int(math.ceil(len(prompt_text.encode("utf-8")) / 4.0))
        return 200, {
            "ok": True,
            "preset": {
                "id": p_def["id"], "project": p_def["project"], "tier": p_def["tier"],
                "category": p_def["category"], "label": p_def["label"],
            },
            "gear": eff_gear,
            "profile": res["profile"],
            "prompt": prompt_text,
            "mode": pack_body["mode"],
            "packed": pack_body["packed"],
            "pack_rel_path": pack_body.get("pack_rel_path"),
            "resolved_files": pack_body["resolved_files"],
            "skipped_optional": res["skipped_optional"],
            "file_specs": pack_body["file_specs"],
            "estimated_tokens": res["estimated_tokens"] + prompt_tok,
        }

    @classmethod
    def handle_get_presets(
        cls,
        paths: WorkspacePaths,
        query_params: Optional[Mapping[str, Sequence[str]]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """HTTP helper serving GET /presets query parameters."""
        qs = query_params or {}
        q_proj = ((qs.get("project") or [None])[0] or "").strip() or None
        q_tier = ((qs.get("tier") or [None])[0] or "").strip().lower() or None
        q_prof = ((qs.get("profile") or [None])[0] or "").strip().lower() or None
        if q_tier and q_tier not in cls.VALID_TIERS:
            allowed = ", ".join(cls.VALID_TIERS)
            return 400, {"ok": False, "error": f"Invalid tier {q_tier!r}; expected {allowed}."}
        try:
            return 200, cls(paths).list_presets(project=q_proj, tier=q_tier, profile=q_prof)
        except (ValueError, OSError) as exc:
            return 400, {"ok": False, "error": str(exc)}

    @classmethod
    def handle_post_seed_preset(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        pack_fn: Callable[..., Tuple[int, Dict[str, Any]]],
    ) -> Tuple[int, Dict[str, Any]]:
        """HTTP helper serving POST /seed-preset JSON payloads."""
        inc_audit = body.get("include_audit_suffix")
        if inc_audit is None:
            inc_audit = body.get("includeAuditSuffix", True)
        return cls(paths).seed_preset(
            pack_fn=pack_fn,
            preset_id=body.get("preset_id") or body.get("presetId"),
            project=body.get("project"),
            tier=body.get("tier"),
            profile=body.get("profile"),
            mode=body.get("mode"),
            pack_name=body.get("pack_name") or body.get("packName"),
            gear=body.get("gear"),
            include_audit_suffix=bool(inc_audit),
            steering_note=str(body.get("steering_note") or body.get("steeringNote") or ""),
        )

setattr(ChatPresetCatalog, "VALID_TIERS", ("baseline", "dev", "comprehensive", "rfq"))
