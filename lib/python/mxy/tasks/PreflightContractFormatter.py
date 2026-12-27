"""Zero-backtick Pre-Batch Mechanical Contract formatter and advisory builder."""

import re
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB.is_dir() and str(_COMMON_LIB) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB))

from mxy.core import workspace  # PromptLoader  # noqa: E402
from .BatchEntropyCalibrator import BatchEntropyCalibrator  # noqa: E402
from .CollaboratorAstCardBuilder import CollaboratorAstCardBuilder  # noqa: E402
from .OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from .PreflightReleaseAndSymbolGuard import PreflightReleaseAndSymbolGuard  # noqa: E402
from .ProjectLocalCapResolver import ProjectLocalCapResolver  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402


class PreflightContractFormatter:
    """Formats Pre-Batch Mechanical Contract Markdown, rows, and batch advisories."""

    NEAR_CEILING_HEADROOM_LINES = 50
    NEAR_CEILING_WARNING = "NEAR_750L_CEILING_DELEGATE_ONLY"
    COLLABORATOR_EXTRACTION_MIN_LINES = 580
    COLLABORATOR_EXTRACTION_WARNING = "EXTRACT_COLLABORATOR_AT_580L"
    MAX_REVERSE_CALLER_SNIPPETS = 8
    STREAM_DROP_ADVISORY_CODE = "CONSECUTIVE_STREAM_DROP_MICRO_BATCH_SPLIT"

    _CACHE_LOCK = threading.Lock()
    _CONTRACT_CACHE: Dict[str, Tuple[int, str]] = {}

    @classmethod
    def formatFileRow(cls, entry: Mapping[str, Any]) -> str:
        """Render one zero-backtick file row for the Pre-Batch Contract."""
        tick = chr(96)
        rel = str(entry.get("rel_path") or "").replace(tick, "")
        mode_lbl = (
            "FILE or synthetic __imports__ PATCH (0-symbol IIFE JS)"
            if entry.get("iife_zero_symbols")
            else ("PATCH mandatory (>= 12 KB)" if entry.get("mandatory_patch") else "FILE (< 12 KB or new)")
        )
        m_ln_cap, sub_cap, sub_cnt, stage_cap = (
            entry.get("method_line_ceiling"),
            entry.get("subpackage_file_cap"),
            entry.get("subpackage_file_count"),
            entry.get("serialized_fn_line_cap"),
        )
        has_strict_m = isinstance(m_ln_cap, int) and m_ln_cap < OoGranularityVerifier.MAX_METHOD_LINES
        sub_sfx = f" / subpkg {sub_cnt}/{sub_cap}" if (isinstance(sub_cap, int) and isinstance(sub_cnt, int)) else ""
        st_sfx = f" / stage <={stage_cap}L" if (isinstance(stage_cap, int) and rel.endswith((".js", ".mjs", ".cjs"))) else ""
        if not entry.get("exists"):
            m_sfx = f" / {m_ln_cap}L method" if has_strict_m else ""
            cap = f"ceiling {entry['line_ceiling']}L / {entry['method_ceiling']}m{m_sfx}{sub_sfx}{st_sfx}" if entry.get("line_ceiling") else "non-OO"
            return f"- {rel}: NEW ({cap}) | mode: {mode_lbl}"
        hr_stamp = str(entry.get("oo_headroom") or "").replace(tick, "").strip()
        sz_lbl = f"{entry['lines']}L ({round(int(entry.get('bytes') or 0) / 1024, 1)} KB)"
        parts = [f"{sz_lbl} {hr_stamp}" if hr_stamp else sz_lbl]
        if entry.get("line_ceiling") is not None:
            hr, f_cap, c_cap = int(entry["line_headroom"]), entry.get("file_line_ceiling"), entry.get("class_line_ceiling")
            tag = (
                f"monolith base {entry['baseline_lines']}+25L" if entry.get("oo_tier") == "legacy_monolith"
                else (f"max {entry['line_ceiling']}L class / {f_cap}L file" if (f_cap and c_cap and f_cap != c_cap) else f"max {entry['line_ceiling']}L")
            ) + (f" (method <={m_ln_cap}L)" if has_strict_m else "") + sub_sfx + st_sfx
            flags = [
                *([cls.NEAR_CEILING_WARNING] if entry.get("near_ceiling") else []),
                *([cls.COLLABORATOR_EXTRACTION_WARNING] if entry.get("collaborator_warning") else []),
            ]
            parts.append(f"{tag}, headroom {'+' if hr >= 0 else ''}{hr}L" + (f" [{', '.join(flags)}]" if flags else ""))
        if entry.get("public_methods") is not None:
            m_str = f"{entry['public_methods']} pub methods"
            if entry.get("method_ceiling") is not None:
                mhr = int(entry["method_headroom"])
                m_str += f" (max {entry['method_ceiling']}m, headroom {'+' if mhr >= 0 else ''}{mhr}m)"
            parts.append(f"{m_str} [{int(entry.get('private_methods') or 0)} private _method, {int(entry.get('property_methods') or 0)} @property exempt]")
        parts.append(f"mode: {mode_lbl}")
        for limit, key, label in ((18, "imported_symbols", "imports"), (20, "patchable_symbols", "patch symbols")):
            vals = [str(s) for s in (entry.get(key) or [])]
            if vals:
                more = f" (+{len(vals) - limit} more)" if len(vals) > limit else ""
                parts.append(f"{label}: {', '.join(vals[:limit])}{more}")
        if entry.get("duplicate_attributes"):
            parts.append(f"duplicate attrs: {', '.join(str(s) for s in entry['duplicate_attributes'])}")
        if entry.get("oo_danger_banner"):
            parts.append(str(entry["oo_danger_banner"]).replace(tick, ""))
        return f"- {rel}: " + " | ".join(parts)

    @classmethod
    def buildStreamDropAdvisory(
        cls, consecutive_drops: Any, chat_scope: Optional[str] = None, batch_id: str = ""
    ) -> Optional[Dict[str, Any]]:
        """Delegate >=2 consecutive ERROR_STREAM step-down advisory to BatchEntropyCalibrator."""
        return BatchEntropyCalibrator.build_stream_drop_advisory(
            consecutive_drops, chat_scope=chat_scope, batch_id=batch_id
        )

    @classmethod
    def loadTemplate(
        cls,
        paths: Optional[WorkspacePaths] = None,
        cache: Optional[Dict[str, Tuple[int, str]]] = None,
        cache_lock: Optional[threading.Lock] = None,
    ) -> str:
        """Load and cache Pre-Batch Mechanical Contract section via PromptLoader."""
        repo_prompts = Path(__file__).resolve().parents[5] / "config" / "prompts"
        eff_cache = cls._CONTRACT_CACHE if cache is None else cache
        eff_lock = cls._CACHE_LOCK if cache_lock is None else cache_lock
        for p_dir in ([paths.prompts_dir] if paths is not None else []) + [repo_prompts]:
            tpl_p = p_dir / "sprint_prebatch_contract.md"
            try:
                mtime_ns = int(tpl_p.stat().st_mtime_ns)
            except OSError:
                continue
            key = str(tpl_p)
            with eff_lock:
                if key in eff_cache and eff_cache[key][0] == mtime_ns:
                    return eff_cache[key][1]
            raw = workspace.PromptLoader(p_dir.parent.parent, p_dir).readPromptTemplate(
                "sprint_prebatch_contract"
            )
            m = re.search(
                r"^##[ \t]+Pre-Batch Mechanical Contract[ \t]*\n([\s\S]*?)(?=^##[ \t]+|\Z)",
                raw,
                re.MULTILINE,
            )
            sec = (m.group(1) if m else raw).strip()
            with eff_lock:
                eff_cache[key] = (mtime_ns, sec)
            return sec
        return ""

    @classmethod
    def collectGlobalVerifiers(cls, norm_rels: Sequence[str]) -> List[str]:
        """Resolve global prompt, AGENTS.md hygiene, and style verifiers for norm_rels."""
        rels = [
            re.sub(r"^(?:\./)+", "", str(r or "").strip()).lstrip("/")
            for r in norm_rels
            if str(r or "").strip()
        ]
        if not rels:
            return []
        has_md = any(r.endswith((".md", ".markdown")) for r in rels)
        has_pr = any(
            r == "AGENTS.md" or r.endswith("/docs/AGENTS.md") or r.startswith("config/prompts/")
            for r in rels
        )
        checks = [
            (has_pr or has_md, "ProjectPromptRegistry.validate_agents_hygiene (<=80-col docs, zero inline backticks, <=25KB/8KB caps)"),
            (has_pr, "ProjectPromptRegistry.validate_sprint_prompt_templates & validate_sprint_lifecycle_sync"),
            (has_md, "CodeValidator.check_markdown_bold_lead_ins (concise bold bullet lead-ins)"),
            (any(r.endswith((".py", ".js", ".mjs", ".cjs")) for r in rels), "OoGranularityVerifier & TestMethodAnchorVerifier (<=750L class, <=110L method, <=80c docstrings, non-noop tests)"),
            (any(r.startswith("chatx/") and r.endswith((".js", ".mjs")) for r in rels), "chatx/bin/check_chatx.js (1-line JSDoc & static SW imports)"),
            (any(r == ".gitignore" or r.endswith("/.gitignore") for r in rels), "GitignoreHygieneVerifier (secret/transient rules & unmasked sources)"),
            (any(r == "core/data/vendor_targets.json" or r.startswith("core/lib/javascript/mxy/core/") for r in rels), "VendorSyncEngine (core/bin/sync_vendor.py downstream parity)"),
        ]
        return [msg for active, msg in checks if active]

    @classmethod
    def buildBatchAdvisories(
        cls,
        file_entries: Sequence[Mapping[str, Any]],
        near_ceiling_files: Sequence[str],
        collab_files: Sequence[str],
        reverse_caller_tests: Sequence[str],
        global_verifiers: Sequence[str] = (),
        caller_assertions: Sequence[str] = (),
    ) -> List[str]:
        """Assemble deduplicated headroom, symbol, shadowing, and caller advisories."""
        advisories: List[str] = []
        if near_ceiling_files:
            advisories.append(
                f"{cls.NEAR_CEILING_WARNING}: {', '.join(near_ceiling_files)} within "
                f"{cls.NEAR_CEILING_HEADROOM_LINES}L of binding ceiling; delegate new logic to a collaborator class."
            )
        if collab_files:
            advisories.append(
                f"{cls.COLLABORATOR_EXTRACTION_WARNING}: {', '.join(collab_files)} >= "
                f"{cls.COLLABORATOR_EXTRACTION_MIN_LINES}L; extract new logic into a dedicated collaborator class."
            )
        skip_codes = {cls.NEAR_CEILING_WARNING, cls.COLLABORATOR_EXTRACTION_WARNING}
        for entry in file_entries:
            for f_adv in entry.get("advisories") or []:
                if f_adv not in skip_codes and f_adv not in advisories:
                    advisories.append(str(f_adv))
        if reverse_caller_tests:
            advisories.append(
                ProjectLocalCapResolver.formatCallerAdvisory(reverse_caller_tests, caller_assertions)
            )
        if global_verifiers:
            advisories.append(f"Global Prompt & Style Verifiers: {'; '.join(global_verifiers)}")
        return advisories

    @classmethod
    def formatContract(
        cls,
        preflight: Mapping[str, Any],
        paths: Optional[WorkspacePaths] = None,
        template_text: Optional[str] = None,
    ) -> str:
        """Hydrate zero-backtick Pre-Batch Contract with top steering banner."""
        from .SprintSteerQueue import SprintSteerQueue

        omit, tick = "__WMC_OMIT_LINE__", chr(96)
        f_rows = [cls.formatFileRow(f) for f in (preflight.get("files") or [])]
        ent = preflight.get("entropy_profile")
        ent_line = omit
        if isinstance(ent, Mapping) and f_rows:
            est_kb = round(int(ent.get("estimated_output_bytes") or 0) / 1024, 1)
            ent_line = (
                f"({ent.get('entropy_tier')}, {ent.get('turn_capacity_target')} capacity) "
                f"{ent.get('recommended_min_files')}-{ent.get('recommended_max_files')} files, "
                f"~{ent.get('target_min_kb')}-{ent.get('target_max_kb')} KB visible output "
                f"(est ~{est_kb} KB, validator cap {ent.get('validator_file_cap')}f)"
            )
        tests = [str(t).replace(tick, "") for t in (preflight.get("impacted_tests") or [])]
        esc = [str(p).replace(tick, "") for p in (preflight.get("escalated_projects") or [])]
        tail = ", ".join(tests[:10]) + (f" (+{len(tests) - 10} more)" if len(tests) > 10 else "")
        esc_s = f"full-suite projects: {', '.join(esc)}" if esc else ""
        imp_line = (f"{tail}; {esc_s}" if (tail and esc_s) else (tail or esc_s)) or omit
        tail_rows = [
            f"- Caller Snippet: {str(s).replace(tick, '')}"
            for s in (preflight.get("reverse_caller_snippets") or [])[: cls.MAX_REVERSE_CALLER_SNIPPETS]
        ]
        adv_list = [str(a).replace(tick, "") for a in (preflight.get("advisories") or [])]
        drop_adv = preflight.get("stream_drop_advisory") or cls.buildStreamDropAdvisory(
            preflight.get("consecutive_stream_drops"), preflight.get("chat_scope"), str(preflight.get("batch_id") or "")
        )
        if isinstance(drop_adv, Mapping) and drop_adv.get("message") and not any(
            a.startswith(cls.STREAM_DROP_ADVISORY_CODE) for a in adv_list
        ):
            adv_list.insert(0, str(drop_adv["message"]).replace(tick, ""))
        g_ver = [str(v).replace(tick, "") for v in (preflight.get("global_verifiers") or [])]
        if g_ver and not any(a.startswith("Global Prompt & Style Verifiers:") for a in adv_list):
            adv_list.append(f"Global Prompt & Style Verifiers: {'; '.join(g_ver)}")
        tail_rows.extend(f"- Advisory: {adv}" for adv in adv_list)
        vars_map = {
            "FILE_CONTRACT_BULLETS": "\n".join(f_rows) or omit,
            "ENTROPY_TARGET_LINE": ent_line,
            "IMPACTED_TESTS_LINE": imp_line,
            "ADVISORY_BULLETS": "\n".join(tail_rows) or omit,
        }
        tpl = cls.loadTemplate(paths) if template_text is None else template_text
        rendered = workspace.PromptLoader.hydrateTemplate(tpl, variables=vars_map)
        base_md = "\n".join(ln for ln in rendered.splitlines() if omit not in ln).strip().replace(tick, "")
        steer_raw = preflight.get("steering_entries")
        if steer_raw is None and isinstance(preflight.get("steering"), Mapping):
            steer_raw = preflight["steering"].get("staged_entries") or preflight["steering"].get("active_entries")
        steer_md = SprintSteerQueue.formatPreflightBanner(
            steer_raw or (), sprint_id=str(preflight.get("sprint_id") or ""), batch_id=str(preflight.get("batch_id") or "")
        ).strip()
        extras = [
            ProjectLocalCapResolver.formatPriorBatchDeltas(preflight.get("prior_batch_deltas") or ()),
            CollaboratorAstCardBuilder.format_markdown(
                preflight.get("collaborator_cards") or (), preflight.get("import_cycle_warnings") or ()
            ),
            PreflightReleaseAndSymbolGuard.format_markdown(
                preflight.get("lockstep_semver_advisory"), preflight.get("cross_batch_symbol_warnings") or ()
            ),
        ]
        sections = [sec for sec in (steer_md, base_md, *(s for s in extras if s)) if sec]
        return "\n\n".join(sections).replace(tick, "").strip()
