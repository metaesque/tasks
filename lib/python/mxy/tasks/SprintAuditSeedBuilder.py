"""Builds Quick-Seed templates and <=120 KB Audit Sprints delta packs."""

from pathlib import Path
import re
import sys
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

_REPO_PROJECTS_ROOT = Path(__file__).resolve().parents[5]
_COMMON_LIB_PYTHON = _REPO_PROJECTS_ROOT / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # PromptLoader  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402


class SprintAuditSeedBuilder:
    """Registers and stages the <=120 KB qs_sprint_audit Quick-Seed workflow."""

    PRESET_ID = "qs_sprint_audit"
    PRESET_LABEL = "Audit Sprints - Incremental Layer-2 Forensic Delta"
    PACK_NAME = "seed_qs_sprint_audit_pack.txt"
    AUDIT_PROMPT_ID = "seed_sprint_audit"
    AUDIT_SUFFIX_MARKER = "<!-- === AUDIT_SUFFIX === -->"
    MAX_SEED_BYTES = 122_880
    MIN_DELTA_BYTES = 32_768
    PREVIEW_ESTIMATE_BYTES = 8_192

    @classmethod
    def _load_seed_sections(
        cls, prompt_id_or_path: str, projects_root: Optional[Path] = None
    ) -> Tuple[str, str]:
        """Load prompt_id via PromptLoader, split AUDIT_SUFFIX, and map {VAR}."""
        stem = Path(str(prompt_id_or_path or "")).stem or str(prompt_id_or_path)
        raw = ""
        if projects_root is not None:
            raw = workspace.PromptLoader(
                projects_root=Path(projects_root)
            ).readPromptTemplate(stem)
        if not raw:
            raw = workspace.PromptLoader(
                projects_root=_REPO_PROJECTS_ROOT
            ).readPromptTemplate(stem)
        parts = raw.split(cls.AUDIT_SUFFIX_MARKER, 1)
        base_raw = parts[0].strip()
        suffix_raw = parts[1].strip() if len(parts) > 1 else ""
        norm_base = workspace.PromptLoader.VAR_MACRO_RE.sub(r"{\1}", base_raw)
        norm_suffix = workspace.PromptLoader.VAR_MACRO_RE.sub(r"{\1}", suffix_raw)
        return norm_base, norm_suffix

    @classmethod
    def build_audit_preset_def(
        cls, projects_root: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Return declarative workflow preset metadata for Audit Sprints."""
        prof_opt = "config/prompts/profiles/{PROFILE}.md"
        base_prompt, audit_suffix = cls._load_seed_sections(
            cls.AUDIT_PROMPT_ID, projects_root=projects_root
        )
        return {
            "id": cls.PRESET_ID,
            "project": "qs",
            "tier": "dev",
            "category": "workflow",
            "label": cls.PRESET_LABEL,
            "gear": "HIGH",
            "default_mode": "auto",
            "pack_name": cls.PACK_NAME,
            "files": ["AGENTS.md"],
            "optional_files": [prof_opt, "qs/docs/AGENTS.md"],
            "base_prompt": base_prompt,
            "audit_suffix": audit_suffix,
        }

    @classmethod
    def version_tier_template(
        cls, version_prompt_file: str, projects_root: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Return Update Version tier template hydrated via PromptLoader."""
        base_prompt, audit_suffix = cls._load_seed_sections(
            version_prompt_file or "seed_update_version",
            projects_root=projects_root,
        )
        if base_prompt and "{PROJECT}/docs/CHANGELOG.md" not in base_prompt:
            base_prompt = re.sub(
                r"(?<![/\w])CHANGELOG\.md\b",
                "{PROJECT}/docs/CHANGELOG.md",
                base_prompt,
                count=1,
            )
        return {
            "label_suffix": "Update Version (Manifest + docs/CHANGELOG.md + Docs + Git Delta)",
            "gear": "HIGH",
            "default_mode": "auto",
            "prompt_file": version_prompt_file,
            "files": ["AGENTS.md", "config/prompts/profiles/{PROFILE}.md"],
            "optional_files": [
                "{PROJECT}/project.json",
                "{PROJECT}/docs/CHANGELOG.md",
                "{PROJECT}/docs/AGENTS.md",
                "{PROJECT}/docs/DESIGN.md",
                "{PROJECT}/docs/DECISIONS.md",
            ],
            "base_prompt": base_prompt,
            "audit_suffix": audit_suffix,
        }

    @classmethod
    def default_fallback_config(
        cls,
        valid_tiers: Sequence[str],
        version_prompt_file: str,
        projects_root: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Return minimal fallback Quick-Seed config including Audit Sprints."""
        base_tpl = {
            "gear": "HIGH",
            "default_mode": "auto",
            "base_prompt": "[{GEAR}]\n### {PROJECT_UPPER} ({TIER}) - Follow AGENTS.md.",
            "audit_suffix": "### INITIAL CHECK - Confirm EOF and wait.",
        }
        prof_opt = "config/prompts/profiles/{PROFILE}.md"
        comp_prompt = (
            "[{GEAR}]\n### {PROJECT_UPPER} (COMPREHENSIVE) - Emit new-tab Recon "
            "[ATTACH] (start_sprint_discovery true), not raw [SPRINT]."
        )
        wf_items = [
            {
                "id": "audiox_corpus_transcribe", "project": "audio", "tier": "dev",
                "label": "AudioX Corpus Chunk Transcription Wave Launcher (transcribe_chunk)",
                "gear": "MED", "pack_name": "seed_audiox_transcribe_pack.txt",
                "files": ["AGENTS.md"], "optional_files": [prof_opt, "audio/docs/AGENTS.md"],
                "base_prompt": "[{GEAR}]\n### AUDIOX CHUNK CORPUS - Use post_batch_hook transcribe_chunk.",
                "audit_suffix": "### INITIAL CHECK - Confirm EOF and wait.",
            },
            {
                "id": "audiox_corpus_synthesize", "project": "audio", "tier": "comprehensive",
                "label": "AudioX 5-File Corpus Synthesis Wave Launcher (corpus_layer_a / corpus_layer_b)",
                "gear": "HIGH", "pack_name": "seed_audiox_corpus_synth_pack.txt",
                "files": ["AGENTS.md"], "optional_files": [prof_opt, "audio/docs/AGENTS.md"],
                "base_prompt": "[{GEAR}]\n### AUDIOX 5-FILE CORPUS - Use corpus_layer_a and corpus_layer_b.",
                "audit_suffix": "### INITIAL CHECK - Confirm EOF and wait.",
            },
            {
                "id": "qs_corpus_synthesize", "project": "qs", "tier": "comprehensive",
                "label": "QS 5-File Chat Corpus Synthesis Wave Launcher (corpus_layer_a / corpus_layer_b)",
                "gear": "HIGH", "pack_name": "seed_qs_corpus_synth_pack.txt",
                "files": ["AGENTS.md"], "optional_files": [prof_opt, "qs/docs/AGENTS.md"],
                "base_prompt": "[{GEAR}]\n### QS 5-FILE CORPUS - Use corpus_layer_a and corpus_layer_b.",
                "audit_suffix": "### INITIAL CHECK - Confirm EOF and wait.",
            },
            cls.build_audit_preset_def(projects_root=projects_root),
        ]
        return {
            "schema_version": 1,
            "default_profile": "gemini_web",
            "tiers": list(valid_tiers),
            "tier_templates": {
                "baseline": {
                    **base_tpl, "label_suffix": "Baseline", "files": ["AGENTS.md"],
                    "optional_files": [
                        prof_opt, "{PROJECT}/docs/AGENTS.md",
                        "{PROJECT}/docs/INTERFACE.md", "{PROJECT}/docs/INVENTORY.md",
                    ],
                },
                "dev": {
                    **base_tpl, "label_suffix": "Dev", "files": ["AGENTS.md", "@bundle:{PROJECT}"],
                    "optional_files": [prof_opt, "WORKSPACE_INTERFACE.md", "WORKSPACE_INVENTORY.md"],
                },
                "comprehensive": {
                    **base_tpl, "label_suffix": "Comprehensive", "base_prompt": comp_prompt,
                    "files": ["AGENTS.md", "@bundle_all:{PROJECT}"],
                    "optional_files": [
                        prof_opt, "WORKSPACE_INTERFACE.md", "WORKSPACE_INVENTORY.md", "@data:{PROJECT}",
                    ],
                },
                "rfq": {
                    **base_tpl, "label_suffix": "RFQ", "files": ["AGENTS.md"],
                    "optional_files": [
                        prof_opt, "{PROJECT}/docs/AGENTS.md", "{PROJECT}/data/mail/rfq_config.json",
                    ],
                },
                "version": cls.version_tier_template(
                    version_prompt_file, projects_root=projects_root
                ),
            },
            "project_overrides": {},
            "workflow_presets": wf_items,
        }

    @classmethod
    def ensure_workflow_list(
        cls, parsed_cfg: Dict[str, Any], projects_root: Path
    ) -> None:
        """Inject qs_sprint_audit into parsed_cfg workflows when qs exists."""
        root_p = Path(projects_root)
        if not (root_p / "qs").is_dir():
            return
        wf_list = list(parsed_cfg.get("workflow_presets") or [])
        if not any(
            isinstance(w, Mapping) and str(w.get("id") or "").strip() == cls.PRESET_ID
            for w in wf_list
        ):
            wf_list.append(cls.build_audit_preset_def(projects_root=root_p))
            parsed_cfg["workflow_presets"] = wf_list

    @classmethod
    def _load_qs_audit_backend(cls, projects_root: Path) -> Optional[Tuple[Any, Any]]:
        """Lazily import mxy.qs Paths and SprintAuditWaveExporter when available."""
        for root_cand in (Path(projects_root), _REPO_PROJECTS_ROOT):
            for sub_rel in ("core/lib/python", "qs/lib/python"):
                lib_dir = root_cand / sub_rel
                if lib_dir.is_dir() and str(lib_dir) not in sys.path:
                    sys.path.insert(0, str(lib_dir))
        if not (Path(projects_root) / "qs").is_dir():
            return None
        try:
            from mxy import qs
            from mxy.qs.takeout.gemini import digest

            return qs.Paths, digest.SprintAuditWaveExporter
        except ImportError:
            return None

    @classmethod
    def peek_delta_bundle(cls, paths: WorkspacePaths) -> Tuple[Optional[str], int]:
        """Inspect cached sprint_audit_delta_pack.txt without rebuilding on GET."""
        delta_p = paths.projects_root / "qs" / "data" / "bundles" / "sprint_audit_delta_pack.txt"
        if delta_p.is_file() and delta_p.stat().st_size > 0:
            return paths.format_rel(delta_p), min(cls.MAX_SEED_BYTES, delta_p.stat().st_size)
        return None, cls.PREVIEW_ESTIMATE_BYTES

    @classmethod
    def stage_delta_bundle(
        cls, paths: WorkspacePaths, overhead_bytes: int = 0
    ) -> Optional[Dict[str, Any]]:
        """Compile <=120 KB SprintAuditWaveExporter delta bundle for /seed-preset."""
        backend = cls._load_qs_audit_backend(paths.projects_root)
        if backend is None:
            return None
        qs_paths_cls, exporter_cls = backend
        qs_paths = qs_paths_cls(projectsRoot=paths.projects_root, environ={})
        safe_overhead = max(0, int(overhead_bytes))
        delta_cap = min(
            cls.MAX_SEED_BYTES,
            max(cls.MIN_DELTA_BYTES, cls.MAX_SEED_BYTES - safe_overhead - 2048),
        )
        built = exporter_cls.buildDeltaPack(
            paths=qs_paths, max_bytes=delta_cap, export_waves=True
        )
        abs_p = Path(built["output_path"])
        if not abs_p.is_file():
            return None
        return {
            "delta_rel_path": paths.format_rel(abs_p),
            "delta_bytes": abs_p.stat().st_size,
            "reducer_prompt": str(built.get("reducer_prompt") or "").strip(),
            "included_count": int(built.get("included_count") or 0),
            "wave_count": int(built.get("wave_count") or 0),
        }
