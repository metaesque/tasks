"""Pre-seeded [SPRINT] manifest normalizer for /composer-queue items."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .BridgeRawFileService import BridgeRawFileService
from .CaptureLaunchAndDownloadHelper import CaptureLaunchAndDownloadHelper
from .CodeValidator import CodeValidator
from .WorkspacePaths import WorkspacePaths


class ComposerSprintSeedNormalizer:
    """Normalizes /composer-queue items and pre-seeded [SPRINT] wave manifests."""

    VALID_MODES = ("stage", "send")
    VALID_TARGETS = ("current", "new", "window")
    VALID_GEARS = ("XHIGH", "HIGH", "MED", "LOW", "NONE")
    _LEADING_GEAR_RE = re.compile(
        r"^\[\s*(?:XHIGH|HIGH|MED|LOW|NONE)\s*\][ \t]*(?:\n+)?",
        re.IGNORECASE,
    )
    _HOME_ROW_MODEL_RE = re.compile(
        r"^/(carbon|neon|hydrogen|argon|auto)"
        r"(?:[ \t]+(xhigh|high|medium|med|low|none))?[ \t]*$",
        re.IGNORECASE,
    )
    _GEAR_LINE_RE = re.compile(
        r"^\[\s*(XHIGH|HIGH|MED|MEDIUM|LOW|NONE)\s*\][ \t]*$",
        re.IGNORECASE,
    )
    _BARE_ID_H1_RE = re.compile(
        r"^#[ \t]+([A-Za-z0-9][A-Za-z0-9_.-]{0,63})[ \t]*$"
    )
    _SPRINT_ID_H1_RE = re.compile(
        r"^#[ \t]+Sprint[ \t]+([A-Za-z0-9][A-Za-z0-9_.-]{0,63})\s*:(.*)$",
        re.IGNORECASE,
    )
    _OUTER_FENCE_RE = re.compile(
        r"^(`{3,})[A-Za-z0-9_.-]*[ \t]*\n([\s\S]*?)\n\1\s*$"
    )
    _STANDALONE_SPRINT_RE = re.compile(
        r"^\[SPRINT\]\s*([\s\S]*?)\s*\[/SPRINT\]$",
        re.IGNORECASE,
    )

    @classmethod
    def extract_standalone_sprint_json(cls, raw_prompt: str) -> Optional[str]:
        """Extract inner JSON text when raw_prompt is a standalone [SPRINT] block."""
        text = (raw_prompt or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text or "[SPRINT]" not in text.upper():
            return None
        text = cls._LEADING_GEAR_RE.sub("", text, count=1).strip()
        m_fence = cls._OUTER_FENCE_RE.match(text)
        if m_fence:
            text = m_fence.group(2).strip()
        m_sprint = cls._STANDALONE_SPRINT_RE.match(text)
        return m_sprint.group(1).strip() if m_sprint else None

    @classmethod
    def _collapseHeadingStack(cls, lines: List[str]) -> List[str]:
        """Deduplicate leading # <ID> and # Sprint <ID>: heading stacks."""
        headings: List[Tuple[str, str, str]] = []
        idx = 0
        while idx < len(lines):
            stripped = lines[idx].strip()
            if not stripped:
                if headings:
                    idx += 1
                    continue
                break
            m_sp = cls._SPRINT_ID_H1_RE.match(stripped)
            if m_sp:
                headings.append(("sprint", m_sp.group(1).lower(), lines[idx]))
                idx += 1
                continue
            m_bare = cls._BARE_ID_H1_RE.match(stripped)
            if m_bare:
                headings.append(("bare", m_bare.group(1).lower(), lines[idx]))
                idx += 1
                continue
            break
        if len(headings) < 2:
            return lines
        sprint_ids = {nid for kind, nid, _ in headings if kind == "sprint"}
        kept: List[str] = []
        emitted: Set[Tuple[str, str]] = set()
        for kind, nid, raw_ln in headings:
            if kind == "bare" and nid in sprint_ids:
                continue
            key = (kind, nid)
            if key in emitted:
                continue
            emitted.add(key)
            kept.append(raw_ln)
        return kept + lines[idx:]

    @classmethod
    def dedupePromptHeaders(cls, prompt: str, gear: str = "NONE") -> str:
        """Collapse stacked /model, [GEAR], and # <ID> headers into one form."""
        text = (prompt or "").replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            return text
        eff_gear = str(gear or "NONE").strip().strip("[]").upper() or "NONE"
        if eff_gear == "MEDIUM":
            eff_gear = "MED"
        elif eff_gear in {"EXTRA HIGH", "X-HIGH"}:
            eff_gear = "XHIGH"
        lines = text.split("\n")
        slash_model: Optional[str] = None
        slash_level: Optional[str] = None
        seen_gear: Optional[str] = None
        idx = 0
        while idx < len(lines):
            stripped = lines[idx].strip()
            if not stripped:
                if slash_model is not None or seen_gear is not None:
                    idx += 1
                    continue
                break
            m_model = cls._HOME_ROW_MODEL_RE.match(stripped)
            if m_model:
                m_name = m_model.group(1).lower()
                m_lvl = (m_model.group(2) or "").lower()
                if m_lvl == "medium":
                    m_lvl = "med"
                if slash_model is None:
                    slash_model = m_name
                    slash_level = m_lvl or None
                elif slash_level is None and m_lvl:
                    slash_level = m_lvl
                idx += 1
                continue
            m_gear = cls._GEAR_LINE_RE.match(stripped)
            if m_gear:
                g_tok = m_gear.group(1).upper()
                if g_tok == "MEDIUM":
                    g_tok = "MED"
                if seen_gear is None:
                    seen_gear = g_tok
                idx += 1
                continue
            break
        body_lines = cls._collapseHeadingStack(lines[idx:])
        header: Optional[str] = None
        if slash_model is not None:
            lvl = slash_level
            if not lvl and slash_model != "auto":
                cand = seen_gear or (eff_gear if eff_gear != "NONE" else None)
                if cand and cand != "NONE":
                    lvl = cand.lower()
            header = f"/{slash_model} {lvl}" if lvl else f"/{slash_model}"
        else:
            chosen = seen_gear or (eff_gear if eff_gear != "NONE" else None)
            if chosen and chosen != "NONE":
                header = f"[{chosen}]"
        if not header:
            return "\n".join(body_lines)
        if body_lines:
            return f"{header}\n" + "\n".join(body_lines)
        return header

    @classmethod
    def resolve_file_specs(
        cls,
        paths: WorkspacePaths,
        files: Optional[Sequence[str]],
        file_specs: Optional[Sequence[Mapping[str, Any]]],
        pack_name: Optional[str],
        pack_mode: str = "auto",
    ) -> List[Dict[str, Any]]:
        """Validate secret blocks and pack or resolve composer file_specs."""
        from .BridgeSecurityGateInspector import BridgeSecurityGateInspector

        resolved: List[Dict[str, Any]] = []
        for sp in file_specs or ():
            if not isinstance(sp, Mapping):
                continue
            if BridgeSecurityGateInspector.is_exec_auth_token_path(
                sp.get("rel_path") or sp.get("path") or sp.get("name")
            ):
                raise ValueError(
                    "Forbidden: .exec_auth_token cannot be staged or packed."
                )
            resolved.append(dict(sp))
        clean_files: List[str] = []
        for raw_f in files or ():
            rel_f = str(raw_f or "").strip()
            if not rel_f:
                continue
            if BridgeSecurityGateInspector.is_exec_auth_token_path(rel_f):
                raise ValueError(
                    "Forbidden: .exec_auth_token cannot be staged or packed."
                )
            if rel_f not in clean_files:
                clean_files.append(rel_f)
        if not clean_files:
            return resolved
        from .BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes

        code, pack_res = BridgePackAndWorkspaceRoutes.execute_pack_request(
            paths, clean_files, mode=pack_mode, pack_name=pack_name
        )
        if code != 200 or not pack_res.get("ok"):
            raise ValueError(
                str(pack_res.get("error") or "Failed to pack composer files.")
            )
        for sp in pack_res.get("file_specs") or ():
            if isinstance(sp, Mapping):
                resolved.append(dict(sp))
        return resolved

    @classmethod
    def normalize_enqueue_fields(
        cls,
        prompt: str,
        mode: str,
        target: str,
        gear: str,
        resolved_specs: Sequence[Mapping[str, Any]],
        chat_scope: Optional[str],
        tab_id: Optional[Any],
    ) -> Tuple[str, str, str, str, Optional[Any], Optional[str], str]:
        """Validate and normalize mode, target, gear, prompt, tab, and selector."""
        eff_mode = str(mode or "stage").strip().lower()
        if eff_mode not in cls.VALID_MODES:
            raise ValueError(
                f"Unsupported composer mode '{mode}' (expected stage or send)."
            )
        eff_target = str(target or "current").strip().lower()
        if eff_target not in cls.VALID_TARGETS:
            raise ValueError(
                f"Unsupported composer target '{target}' "
                "(expected current, new, or window)."
            )
        eff_gear = str(gear or "NONE").strip().strip("[]").upper() or "NONE"
        if eff_gear == "MEDIUM":
            eff_gear = "MED"
        elif eff_gear in {"EXTRA HIGH", "X-HIGH"}:
            eff_gear = "XHIGH"
        if eff_gear not in cls.VALID_GEARS:
            raise ValueError(f"Unsupported gear '{gear}'.")
        eff_prompt = cls.dedupePromptHeaders(prompt, gear=eff_gear)
        if not eff_prompt.strip() and not resolved_specs:
            raise ValueError(
                "Composer queue item requires non-empty prompt or file_specs."
            )
        norm_tab: Optional[Any] = None
        if tab_id is not None and str(tab_id).strip() != "":
            s_tab = str(tab_id).strip()
            norm_tab = int(s_tab) if s_tab.isdigit() else tab_id
        norm_scope = (
            str(chat_scope).strip()
            if chat_scope and str(chat_scope).strip()
            else None
        )
        if eff_target == "window":
            selector = "new_window"
        elif eff_target == "new":
            selector = "new_tab"
        elif norm_tab is not None:
            selector = f"tab:{norm_tab}"
        elif norm_scope:
            selector = f"scope:{norm_scope}"
        else:
            selector = "last_focused"
        return (
            eff_mode,
            eff_target,
            eff_gear,
            eff_prompt,
            norm_tab,
            norm_scope,
            selector,
        )

    @classmethod
    def _build_binary_spec_for_rel(
        cls,
        paths: WorkspacePaths,
        raw_rel: str,
        upload_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validate workspace containment and build a /raw-file binary file_spec."""
        resolved_pair, err_resp = BridgeRawFileService.resolve_raw_target(
            paths, raw_rel
        )
        if err_resp is not None or resolved_pair is None:
            detail = (
                err_resp[1].get("error")
                if err_resp and isinstance(err_resp[1], Mapping)
                else f"Invalid binary input path: {raw_rel}"
            )
            raise ValueError(str(detail))
        norm_rel, file_path = resolved_pair
        return BridgeRawFileService.build_binary_file_spec(
            paths, file_path, rel_path=norm_rel, upload_name=upload_name
        )

    @classmethod
    def _partition_turn1_files(
        cls,
        paths: WorkspacePaths,
        manifest: Mapping[str, Any],
        batch1: Mapping[str, Any],
        explicit_files: Optional[Sequence[str]],
        wave_pack_rel: Optional[str],
    ) -> Tuple[List[str], List[Dict[str, Any]]]:
        """Separate shared/Batch-1 text pack paths from Batch-1 /raw-file specs."""
        from .BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes
        from .BridgeSecurityGateInspector import BridgeSecurityGateInspector

        text_paths: List[str] = []
        seen_text: Set[str] = set()
        binary_specs: List[Dict[str, Any]] = []
        seen_bin: Set[str] = set()

        def add_text_rel(raw_p: str) -> None:
            if BridgeSecurityGateInspector.is_exec_auth_token_path(raw_p):
                raise ValueError(
                    "Forbidden: .exec_auth_token cannot be staged or packed."
                )
            target_p, p_err = paths.resolve_safe_file_target(raw_p)
            if p_err is not None or target_p is None:
                raise ValueError(p_err or f"Unsafe path: {raw_p}")
            if not target_p.is_file():
                raise ValueError(f"File not found: {paths.format_rel(target_p)}")
            norm_rel = paths.format_rel(target_p)
            if BridgePackAndWorkspaceRoutes.is_packable_text_file(target_p):
                if norm_rel not in seen_text:
                    seen_text.add(norm_rel)
                    text_paths.append(norm_rel)

        for ctx_rel in manifest.get("context_files") or ():
            s_ctx = str(ctx_rel or "").strip()
            if s_ctx and not BridgeRawFileService.is_binary_media_path(s_ctx):
                add_text_rel(s_ctx)

        extras = list(explicit_files or ())
        if wave_pack_rel and str(wave_pack_rel).strip():
            extras.append(str(wave_pack_rel).strip())
        for ext_rel in extras:
            s_ext = str(ext_rel or "").strip()
            if not s_ext:
                continue
            if BridgeRawFileService.is_binary_media_path(s_ext):
                b_spec = cls._build_binary_spec_for_rel(paths, s_ext)
                if b_spec["rel_path"] not in seen_bin:
                    seen_bin.add(b_spec["rel_path"])
                    binary_specs.append(b_spec)
            else:
                add_text_rel(s_ext)

        for item in batch1.get("input_files") or ():
            if isinstance(item, str):
                s_in = item.strip()
                if not s_in:
                    continue
                if BridgeRawFileService.is_binary_media_path(s_in):
                    b_spec = cls._build_binary_spec_for_rel(paths, s_in)
                    if b_spec["rel_path"] not in seen_bin:
                        seen_bin.add(b_spec["rel_path"])
                        binary_specs.append(b_spec)
                else:
                    add_text_rel(s_in)
            elif isinstance(item, Mapping):
                raw_rel = item.get("rel_path") or item.get("path")
                up_name = item.get("upload_name") or item.get("name")
                if raw_rel:
                    b_spec = cls._build_binary_spec_for_rel(
                        paths,
                        str(raw_rel),
                        upload_name=str(up_name) if up_name else None,
                    )
                    if b_spec["rel_path"] not in seen_bin:
                        seen_bin.add(b_spec["rel_path"])
                        binary_specs.append(b_spec)
                else:
                    raw_url = (
                        item.get("raw_url")
                        or item.get("raw_file_path")
                        or item.get("url")
                        or ""
                    )
                    key = f"url:{raw_url}:{up_name}"
                    if key not in seen_bin:
                        seen_bin.add(key)
                        spec_copy = dict(item)
                        spec_copy["is_binary"] = True
                        if raw_url and "raw_url" not in spec_copy:
                            spec_copy["raw_url"] = str(raw_url)
                        binary_specs.append(spec_copy)
        return text_paths, binary_specs

    @classmethod
    def build_runtime_plan_and_seed_state(
        cls,
        manifest: Mapping[str, Any],
        shared_text_files: Sequence[str],
        turn1_prompt: str,
        turn1_gear: str,
        pack_name: str,
        should_send: bool,
    ) -> Dict[str, Any]:
        """Construct seed_sprint_state matching GemX SprintController handoffs."""
        auth_files: Set[str] = set()
        cloned_batches: List[Dict[str, Any]] = []
        for batch in manifest.get("batches") or ():
            if not isinstance(batch, Mapping):
                continue
            b_copy = dict(batch)
            b_copy["expected_files"] = list(batch.get("expected_files") or ())
            if "input_files" in batch:
                b_copy["input_files"] = [
                    dict(x) if isinstance(x, Mapping) else x
                    for x in (batch.get("input_files") or ())
                ]
            cloned_batches.append(b_copy)
            for rel in b_copy["expected_files"]:
                low = str(rel or "").strip().lower()
                if low and low != "config/probe" and not low.startswith("config/probe/"):
                    auth_files.add(str(rel))

        kind = str(manifest.get("kind") or "impl")
        autonomy = "manual" if kind == "design" else str(manifest.get("autonomy_mode") or "yolo")
        plan: Dict[str, Any] = {
            "sprint_id": str(manifest["sprint_id"]),
            "name": str(manifest.get("name") or manifest.get("title") or ""),
            "title": str(manifest.get("title") or manifest.get("name") or ""),
            "kind": kind,
            "autonomy_mode": autonomy,
            "data_only": bool(manifest.get("data_only")),
            "target_projects": list(manifest.get("target_projects") or ()),
            "max_discovery_turns": 0,
            "context_files": list(shared_text_files),
            "manual_actions": [dict(a) for a in (manifest.get("manual_actions") or ())],
            "isStageZeroDiscovery": False,
            "batches": cloned_batches,
            "currentBatchIndex": 0,
            "authorizedControlPlaneFiles": sorted(auth_files),
            "updateHistory": [],
        }
        for opt_key in ("post_batch_hook", "tier", "model"):
            if manifest.get(opt_key):
                plan[opt_key] = manifest[opt_key]

        batch1 = cloned_batches[0] if cloned_batches else {}
        manifest_copy = {**dict(manifest), "context_files": list(shared_text_files)}
        return {
            "kind": "manifest",
            "sprint_id": plan["sprint_id"],
            "plan": plan,
            "manifest": manifest_copy,
            "remainingManifest": manifest_copy,
            "autonomyMode": autonomy,
            "yoloAutoStart": False if kind == "design" else (autonomy == "yolo"),
            "maxDiscoveryTurns": 0,
            "dataOnly": plan["data_only"],
            "manualActions": list(plan["manual_actions"]),
            "currentBatchIndex": 0,
            "batchId": str(batch1.get("id") or ""),
            "gear": turn1_gear,
            "nextGear": turn1_gear,
            "shouldSend": bool(should_send),
            "sent": bool(should_send),
            "handoffPrompt": turn1_prompt,
            "seedPrompt": turn1_prompt,
            "packName": pack_name,
            "sharedContextFiles": list(shared_text_files),
            "batchInputFiles": list(batch1.get("input_files") or ()),
        }

    @classmethod
    def normalize_enqueue_request(
        cls,
        paths: WorkspacePaths,
        prompt: str = "",
        mode: str = "stage",
        target: str = "current",
        gear: str = "NONE",
        files: Optional[Sequence[str]] = None,
        file_specs: Optional[Sequence[Mapping[str, Any]]] = None,
        pack_name: Optional[str] = None,
        chat_scope: Optional[str] = None,
        tab_id: Optional[Any] = None,
        wave_pack_rel: Optional[str] = None,
        target_alias: Optional[str] = None,
        warmup_turn1: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Normalize a standard or pre-seeded [SPRINT] composer enqueue payload."""
        norm_alias = str(target_alias or "").strip().lower() or None
        if norm_alias and norm_alias.startswith("alias:"):
            norm_alias = norm_alias[6:].strip() or None
        if warmup_turn1 is not None and not isinstance(warmup_turn1, bool):
            raise ValueError("Composer 'warmup_turn1' must be a boolean.")
        inner_json = cls.extract_standalone_sprint_json(prompt)
        if inner_json is not None:
            validator = CodeValidator()
            raw_obj, j_err = validator.validate_json_block(inner_json)
            if j_err is not None or not isinstance(raw_obj, dict):
                raise ValueError(
                    f"Invalid JSON in [SPRINT] block: {j_err or 'expected object'}"
                )
            if not CaptureLaunchAndDownloadHelper.is_batchless_sprint_object(raw_obj):
                prep_obj, p_err = (
                    CaptureLaunchAndDownloadHelper._prepare_and_enrich_sprint_dict(raw_obj)
                )
                if p_err is not None or prep_obj is None:
                    raise ValueError(p_err or "Invalid [SPRINT] manifest.")
                from .CaptureDirectiveValidator import CaptureDirectiveValidator

                manifest, m_err = CaptureDirectiveValidator.validate_sprint_manifest(
                    paths,
                    validator,
                    json.dumps(prep_obj, ensure_ascii=False),
                    allow_legacy_sprint_id=True,
                )
                if m_err is not None or manifest is None:
                    raise ValueError(m_err or "Invalid [SPRINT] manifest.")
                if int(manifest.get("max_discovery_turns") or 0) == 0 and manifest.get(
                    "batches"
                ):
                    return cls._finalize_preseeded_enqueue(
                        paths=paths,
                        manifest=manifest,
                        mode=mode,
                        target=target,
                        files=files,
                        file_specs=file_specs,
                        pack_name=pack_name,
                        chat_scope=chat_scope,
                        tab_id=tab_id,
                        wave_pack_rel=wave_pack_rel,
                        target_alias=norm_alias,
                        warmup_turn1=warmup_turn1,
                    )

        merged_files = list(files or ())
        if wave_pack_rel and str(wave_pack_rel).strip():
            w_rel = str(wave_pack_rel).strip()
            if w_rel not in merged_files:
                merged_files.append(w_rel)
        resolved_specs = cls.resolve_file_specs(paths, merged_files, file_specs, pack_name)
        (
            eff_mode,
            eff_target,
            eff_gear,
            eff_prompt,
            norm_tab,
            norm_scope,
            target_selector,
        ) = cls.normalize_enqueue_fields(
            prompt, mode, target, gear, resolved_specs, chat_scope, tab_id
        )
        eff_selector = f"alias:{norm_alias}" if norm_alias else target_selector
        extra_fields: Dict[str, Any] = {}
        if warmup_turn1 is not None:
            extra_fields["warmup_turn1"] = warmup_turn1
        return {
            "mode": eff_mode,
            "target": eff_target,
            "target_alias": norm_alias,
            "target_selector": eff_selector,
            "gear": eff_gear,
            "prompt": eff_prompt,
            "file_specs": resolved_specs,
            "pack_name": pack_name,
            "chat_scope": norm_scope,
            "tab_id": norm_tab,
            "extra_fields": extra_fields,
        }

    @classmethod
    def _finalize_preseeded_enqueue(
        cls,
        paths: WorkspacePaths,
        manifest: Dict[str, Any],
        mode: str,
        target: str,
        files: Optional[Sequence[str]],
        file_specs: Optional[Sequence[Mapping[str, Any]]],
        pack_name: Optional[str],
        chat_scope: Optional[str],
        tab_id: Optional[Any],
        wave_pack_rel: Optional[str],
        target_alias: Optional[str] = None,
        warmup_turn1: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Build Batch-1 files, prompt, gear, and seed_sprint_state for a wave."""
        batch1 = manifest["batches"][0]
        if pack_name is not None and str(pack_name).strip():
            safe_pack, n_err = paths.sanitize_pack_filename(pack_name)
            if n_err is not None or safe_pack is None:
                raise ValueError(n_err or "Invalid pack_name.")
            eff_pack_name = CaptureLaunchAndDownloadHelper.format_short_pack_name(
                raw_name=safe_pack
            )
        else:
            eff_pack_name = CaptureLaunchAndDownloadHelper.format_short_pack_name(
                sprint_id=manifest["sprint_id"], batch_id=batch1["id"]
            )

        text_paths, batch1_bin_specs = cls._partition_turn1_files(
            paths, manifest, batch1, files, wave_pack_rel
        )
        resolved_specs = cls.resolve_file_specs(
            paths,
            text_paths if text_paths else None,
            file_specs,
            eff_pack_name,
            pack_mode="pack" if text_paths else "auto",
        )
        existing_rels = {
            str(sp.get("rel_path") or "")
            for sp in resolved_specs
            if sp.get("rel_path")
        }
        for bin_sp in batch1_bin_specs:
            b_rel = str(bin_sp.get("rel_path") or "")
            if not b_rel or b_rel not in existing_rels:
                if b_rel:
                    existing_rels.add(b_rel)
                resolved_specs.append(bin_sp)

        req_mode = "stage" if manifest.get("kind") == "design" else mode
        batch1_gear = str(batch1.get("gear") or "MED").strip().upper()
        batch1_prompt = str(batch1.get("prompt") or "")
        (
            eff_mode,
            eff_target,
            eff_gear,
            eff_prompt,
            norm_tab,
            norm_scope,
            target_selector,
        ) = cls.normalize_enqueue_fields(
            batch1_prompt,
            req_mode,
            target,
            batch1_gear,
            resolved_specs,
            chat_scope,
            tab_id,
        )
        norm_manifest = {**manifest, "context_files": list(text_paths)}
        seed_state = cls.build_runtime_plan_and_seed_state(
            norm_manifest,
            text_paths,
            turn1_prompt=eff_prompt,
            turn1_gear=eff_gear,
            pack_name=eff_pack_name,
            should_send=(eff_mode == "send"),
        )
        extra_fields: Dict[str, Any] = {
            "sprint_id": norm_manifest["sprint_id"],
            "is_preseeded_sprint": True,
            "sprint_manifest": norm_manifest,
            "seed_sprint_state": seed_state,
        }
        if warmup_turn1 is not None:
            extra_fields["warmup_turn1"] = warmup_turn1
        eff_selector = f"alias:{target_alias}" if target_alias else target_selector
        return {
            "mode": eff_mode,
            "target": eff_target,
            "target_alias": target_alias,
            "target_selector": eff_selector,
            "gear": eff_gear,
            "prompt": eff_prompt,
            "file_specs": resolved_specs,
            "pack_name": eff_pack_name,
            "chat_scope": norm_scope,
            "tab_id": norm_tab,
            "extra_fields": extra_fields,
        }
