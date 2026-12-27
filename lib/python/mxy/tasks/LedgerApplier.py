"""Applies [TODO]/[REM]/[ADD]/[JSON]/[PATCH] blocks, forwards contact upserts, and runs RFQ v6.1 draft."""

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.tasks.AddendumNumberer import AddendumNumberer
from mxy.tasks.AtomicFileStager import AtomicFileStager
from mxy.tasks.CaptureParser import CaptureParser
from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.GitThreeWayMerger import GitThreeWayMerger
from mxy.tasks.JsonPatchApplier import JsonPatchApplier
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier
from mxy.tasks.TodoDagScheduler import TodoDagScheduler
from mxy.tasks.WorkspacePaths import WorkspacePaths


class LedgerApplier:
    """Applies parsed capture channels idempotently and coordinates RFQ/contact drafting."""

    APPEND_TAGS = ("TODO", "REM", "ADD")

    def __init__(
        self,
        paths: WorkspacePaths,
        stager: Optional[AtomicFileStager] = None,
        numberer: Optional[AddendumNumberer] = None,
        scheduler: Optional[TodoDagScheduler] = None,
        validator: Optional[CodeValidator] = None,
        symbol_applier: Optional[SymbolPatchApplier] = None,
        json_applier: Optional[JsonPatchApplier] = None,
        patch_registry: Optional[Any] = None,
        merger: Optional[GitThreeWayMerger] = None,
    ) -> None:
        """Wire dependencies for capture ingestion, surgical patching, 3-way merge, & ledgers."""
        from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry

        self.paths = paths
        self.validator = validator or CodeValidator()
        self.stager = stager or AtomicFileStager(paths, self.validator)
        self.numberer = numberer or AddendumNumberer()
        self.scheduler = scheduler or TodoDagScheduler(self.validator)
        self.symbol_applier = symbol_applier or SymbolPatchApplier(self.validator)
        self.json_applier = json_applier or JsonPatchApplier(self.validator)
        self.patch_registry = patch_registry or PatchFormatRegistry(
            validator=self.validator, symbol_applier=self.symbol_applier, json_applier=self.json_applier
        )
        self.merger = merger or GitThreeWayMerger(
            paths, validator=self.validator, patch_registry=self.patch_registry
        )

    def resolve_patches(
        self,
        patch_entries: Sequence[Tuple[str, Path, str]],
        base_overrides: Optional[Dict[str, str]] = None,
        base_hashes: Optional[Mapping[str, str]] = None,
    ) -> Tuple[List[Tuple[str, Path, str]], List[Dict[str, Any]]]:
        """Resolve patch entries sequentially against overrides, live disk, or 3-way BASE merge."""
        resolved_by_rel: Dict[str, Tuple[str, Path, str]] = {}
        ordered_rels: List[str] = []
        working_content: Dict[str, str] = {}
        patch_errors: List[Dict[str, Any]] = []
        b_map = {str(k).strip().lstrip("./"): str(v).strip().lower() for k, v in (base_hashes or {}).items() if v}

        def _err(
            rel: str, tp: Path, line_no: int, msg: str, body: str,
            cand: Optional[str] = None, status_code: int = 400,
        ) -> None:
            patch_errors.append({
                "channel": "PATCH", "rel_path": rel, "target_path": tp, "line": line_no,
                "message": msg, "patch_body": body, "candidate_content": cand, "status_code": status_code,
            })

        grouped_drifted: Dict[str, List[str]] = {}
        for _r, tp, pb in patch_entries:
            nr = self.paths.format_rel(tp)
            if (base_overrides is None or nr not in base_overrides) and nr in b_map and tp.is_file():
                grouped_drifted.setdefault(nr, []).append(pb)

        handled_three_way: Set[str] = set()
        for _raw_rel, target_p, patch_body in patch_entries:
            norm_rel = self.paths.format_rel(target_p)
            if norm_rel in handled_three_way:
                continue
            if norm_rel in grouped_drifted:
                handled_three_way.add(norm_rel)
                live_src = target_p.read_text(encoding="utf-8", errors="replace")
                if not GitThreeWayMerger.compute_sha256(live_src).startswith(b_map[norm_rel]):
                    m_res = self.merger.merge_patch_write(
                        norm_rel, target_p, grouped_drifted[norm_rel], b_map[norm_rel], stage_result=False
                    )
                    if m_res.get("ok"):
                        ordered_rels.append(norm_rel)
                        resolved_by_rel[norm_rel] = (norm_rel, target_p, m_res["content"])
                        continue
                    if m_res.get("status") in ("conflict", "validation_failed", "invalid_patch"):
                        msg = str(m_res.get("error") or f"Failed 3-way merge on [PATCH:{norm_rel}].")
                        _err(norm_rel, target_p, CaptureParser.extract_error_line(msg), msg, patch_body, m_res.get("candidate_content"), int(m_res.get("status_code") or 409))
                        continue
                handled_three_way.discard(norm_rel)
                grouped_drifted.pop(norm_rel, None)

            if norm_rel not in working_content:
                if base_overrides is not None and norm_rel in base_overrides:
                    working_content[norm_rel] = base_overrides[norm_rel]
                elif target_p.is_file():
                    try:
                        working_content[norm_rel] = target_p.read_text(encoding="utf-8", errors="replace")
                    except OSError as exc:
                        _err(norm_rel, target_p, 1, f"Cannot read patch target {norm_rel}: {exc}", patch_body)
                        continue
                else:
                    _err(norm_rel, target_p, 1, f"Patch target file does not exist on disk: {norm_rel}", patch_body)
                    continue

            current_src = working_content[norm_rel]
            if not self.patch_registry.supports_path(target_p):
                _err(norm_rel, target_p, 1, f"Unsupported file extension {target_p.suffix.lower()!r} for [PATCH:{norm_rel}].", patch_body)
                continue

            spliced_raw, splice_err = self.patch_registry.apply_patch(current_src, patch_body, target_p)
            if (splice_err is not None or spliced_raw is None) and (base_overrides is None or norm_rel not in base_overrides) and target_p.is_file():
                fb_res = self.merger.merge_patch_write(norm_rel, target_p, [patch_body], stage_result=False)
                if fb_res.get("ok"):
                    spliced_raw, splice_err = fb_res["content"], None
            if splice_err is not None or spliced_raw is None:
                err_msg = splice_err or f"Failed to splice [PATCH:{norm_rel}]."
                _err(norm_rel, target_p, CaptureParser.extract_error_line(err_msg), err_msg, patch_body)
                continue

            norm_candidate = self.validator.normalize_chunk(target_p, spliced_raw)
            valid_body, val_err = self.validator.validate_file_content(norm_rel, target_p, spliced_raw)
            if val_err is not None:
                _err(norm_rel, target_p, CaptureParser.extract_error_line(val_err), val_err, patch_body, norm_candidate)
                continue

            working_content[norm_rel] = valid_body
            if norm_rel not in ordered_rels:
                ordered_rels.append(norm_rel)
            resolved_by_rel[norm_rel] = (norm_rel, target_p, valid_body)

        return ([], patch_errors) if patch_errors else ([resolved_by_rel[r] for r in ordered_rels], [])

    def _ensure_rfq_python_path(self) -> None:
        """Ensure mxy.mail is importable even when WorkspacePaths uses a temp test root."""
        candidates = (
            self.paths.rfq_project_root / "lib" / "python",
            Path(__file__).resolve().parents[5] / "mail" / "lib" / "python",
        )
        for lib_dir in candidates:
            if (lib_dir / "mxy" / "mail").is_dir() and str(lib_dir) not in sys.path:
                sys.path.insert(0, str(lib_dir))

    @staticmethod
    def _validate_rfq_contact_inputs(
        contacts_raw: Any,
        facts_raw: Any,
        cfg: Any,
        renderer: Any,
        parse_roles_fn: Any,
    ) -> None:
        """Validate contacts_to_upsert OPSEC rules and facts_extracted keys."""
        for idx, c_item in enumerate(contacts_raw or (), 1):
            if not isinstance(c_item, dict):
                raise ValueError(f"contacts_to_upsert[{idx}] must be an object.")
            raw_cat = str(
                c_item.get("primary_category") or c_item.get("category") or ""
            ).strip()
            norm_cat = cfg.validateCategory(raw_cat)
            raw_name = str(c_item.get("name") or "").strip()
            if not raw_name:
                raise ValueError(f"contacts_to_upsert[{idx}] is missing 'name'.")
            roles = [
                cfg.validateCategory(r) for r in parse_roles_fn(c_item.get("roles"))
            ]
            raw_tier = c_item.get("opsec_tier")
            explicit_tier = (
                int(raw_tier)
                if isinstance(raw_tier, int) and not isinstance(raw_tier, bool)
                else None
            )
            policy = cfg.resolvePolicy(
                primary_category=norm_cat,
                roles=roles,
                nda_signed=bool(c_item.get("nda_signed", False)),
                explicit_opsec_tier=explicit_tier,
                extra_forbidden=c_item.get("forbidden_outbound_substrings") or (),
            )
            init_subj = str(c_item.get("initial_subject") or "").strip()
            init_md = str(
                c_item.get("initial_markdown") or c_item.get("initial_body") or ""
            ).strip()
            if init_subj or init_md:
                cfg.validateOutbound(
                    subject=init_subj,
                    plain_body=renderer.stripMd(init_md),
                    html_body=renderer.markdownToHtml(init_md),
                    context_label=raw_name,
                    override_forbidden=policy["forbidden_outbound_substrings"],
                )
        for idx, f_item in enumerate(facts_raw or (), 1):
            if not isinstance(f_item, dict):
                raise ValueError(f"facts_extracted[{idx}] must be an object.")
            if not str(f_item.get("rfq_key") or f_item.get("key") or "").strip():
                raise ValueError(f"facts_extracted[{idx}] is missing 'rfq_key'.")

    def forward_rfq_contact_updates(
        self,
        parsed_obj: Dict[str, Any],
        project_slug: str,
    ) -> Tuple[Dict[str, Any], List[str], Optional[str]]:
        """Validate and apply contacts_to_upsert & facts_extracted into data/rfq/."""
        contacts_raw = parsed_obj.get("contacts_to_upsert")
        facts_raw = parsed_obj.get("facts_extracted")
        if contacts_raw is None and facts_raw is None:
            return parsed_obj, [], None
        if contacts_raw is not None and not isinstance(contacts_raw, list):
            return parsed_obj, [], "'contacts_to_upsert' in [JSON] must be a list."
        if facts_raw is not None and not isinstance(facts_raw, list):
            return parsed_obj, [], "'facts_extracted' in [JSON] must be a list."
        if not contacts_raw and not facts_raw:
            return parsed_obj, [], None

        self._ensure_rfq_python_path()
        from mxy.mail import catalog, core, message

        rfq_paths = core.Paths(
            projects_root=self.paths.projects_root,
            domain_project=project_slug,
        )
        rfq_paths.ensureDirs()
        cfg = core.ProjectConfig.load(rfq_paths.configPath, domain_project=project_slug)
        renderer = message.HtmlRenderer(
            sender_email=cfg.gmail_user,
            signature_exact_matches=cfg.signature_exact_matches,
            signature_prefix_matches=cfg.signature_prefix_matches,
            ref_labels=(cfg.ref_label, "RFQ Reference", "Reference"),
        )
        try:
            self._validate_rfq_contact_inputs(
                contacts_raw, facts_raw, cfg, renderer, catalog.PackageCatalog.parseRoles
            )
        except ValueError as val_err:
            return parsed_obj, [], str(val_err)

        mgr = catalog.ContactUpserter(rfq_paths, config=cfg)
        written_rels: List[str] = []
        sanitized_obj = dict(parsed_obj)
        if contacts_raw:
            upsert_res = mgr.applyUpserts(contacts_raw)
            sanitized_contacts: List[Dict[str, Any]] = []
            for res_item, raw_c in zip(upsert_res, contacts_raw):
                for key in ("shard_path", "note_path"):
                    cand_p = res_item.get(key)
                    if isinstance(cand_p, Path) and cand_p.is_file():
                        rel_p = self.paths.format_rel(cand_p)
                        if rel_p not in written_rels:
                            written_rels.append(rel_p)
                c_copy = dict(raw_c)
                if "note" in c_copy:
                    c_copy["logged_note"] = c_copy.pop("note")
                sanitized_contacts.append(c_copy)
            sanitized_obj["contacts_to_upsert"] = sanitized_contacts

        pkg_cat = catalog.PackageCatalog(renderer=renderer, config=cfg)
        if rfq_paths.templatePath.is_file() and rfq_paths.vendorsJsonPath.is_file():
            all_records = pkg_cat.buildMessages(
                rfq_paths.templatePath, rfq_paths.vendorsJsonPath
            )
        else:
            all_records = pkg_cat.buildContacts(rfq_paths.contactsDir)

        rfq_state: Dict[str, Any] = {}
        if rfq_paths.statePath.is_file():
            try:
                loaded_st = json.loads(rfq_paths.statePath.read_text(encoding="utf-8"))
                if isinstance(loaded_st, dict):
                    rfq_state = loaded_st
            except Exception:
                rfq_state = {}

        c_ledger = mgr.loadLedger()
        if facts_raw:
            mgr.mergeFacts(c_ledger, facts_raw)
        summary_p = mgr.saveLedger(c_ledger, all_records, state=rfq_state)
        for out_p in (rfq_paths.contactsLedgerPath, summary_p):
            if out_p.is_file():
                rel_o = self.paths.format_rel(out_p)
                if rel_o not in written_rels:
                    written_rels.append(rel_o)
        return sanitized_obj, written_rels, None

    def load_state(self) -> Dict[str, Any]:
        """Load ingestion hash state from tasks/data/.sync_todos_state.json (with fallback)."""
        for cand in [self.paths.sync_state_path, *self.paths.legacy_sync_state_paths]:
            if cand.exists():
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    data.setdefault("ingested_files", {})
                    data.setdefault("ingested_block_hashes", [])
                    data.setdefault("last_ingested_download_mtime", 0.0)
                    return data
                except Exception:
                    pass
        return {"ingested_files": {}, "ingested_block_hashes": [], "last_ingested_download_mtime": 0.0}

    def save_state(self, state: Dict[str, Any]) -> None:
        """Persist ingestion hash state atomically into tasks/data/.sync_todos_state.json."""
        target = self.paths.sync_state_path
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(target)

    def sha256_raw(self, text: str) -> str:
        """Compute normalized raw SHA-256 digest of a capture file."""
        s = text[1 :] if text.startswith(CodeValidator.BOM) else text
        return hashlib.sha256(s.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()

    def _notify_sprint_state_ledger(
        self,
        blocks: Dict[str, Any],
        written_rels: Sequence[str],
        source_label: str,
    ) -> None:
        """Record applied files, manifests, and updates into SprintStateLedger."""
        if (
            not written_rels
            and not blocks.get("SPRINT")
            and not blocks.get("SPRINT_UPDATE")
        ):
            return
        try:
            from mxy.tasks.SprintStateLedger import SprintStateLedger

            SprintStateLedger(self.paths).record_external_writes(
                written_rels=written_rels,
                source_label=source_label,
                sprint_manifests=blocks.get("SPRINT"),
                sprint_updates=blocks.get("SPRINT_UPDATE"),
            )
        except Exception:
            pass

    def _sha256_norm(self, text: str) -> str:
        norm = " ".join(
            self.validator.unescape_brackets(self.validator.clean_zero_width(text)).split()
        )
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    def _ensure_header(self, path: Path, kind: str) -> None:
        if path.exists() and path.stat().st_size > 0:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        m_ver = re.search(r"_v([0-9]+)(?:_|\.)", path.name, re.IGNORECASE)
        ver_int = int(m_ver.group(1)) if m_ver else self.paths.detect_active_version()
        if kind == "REM":
            prior_pb = self.paths.find_prior_playbook(ver_int)
            if prior_pb is not None and prior_pb.exists():
                shutil.copy2(prior_pb, path)
                print(f"  + Initialized {path.name} by carrying forward {prior_pb.name}")
                return
        titles = {
            "TODO": f"# Master Action-Item & Execution Ledger (v{ver_int}.0)\n\n",
            "REM": f"# Operational Playbook (v{ver_int}.0) - Legal, Tax, Banking & Procurement Rules\n\n*Append-only repository of verified statutory rules and execution lessons.*\n\n",
            "ADD": f"# Master Specification Addendum (v{ver_int}.0) - Pending Compilation Deltas\n\n*Append-only queue of architectural, BOM, and financial deltas.*\n\n",
        }
        path.write_text(titles[kind], encoding="utf-8")

    def _filter_duplicate_todos(
        self, block_text: str, existing_ids: Set[str]
    ) -> Tuple[str, List[str]]:
        kept: List[str] = []
        skipped: List[str] = []
        tasks_kept = 0
        saw_tasks = False

        for line in block_text.splitlines():
            parsed = self.scheduler.parse_task_bullet(line)
            if parsed:
                saw_tasks = True
                tid = self.scheduler.extract_explicit_task_id(parsed[1])
                if tid and tid in existing_ids:
                    skipped.append(tid)
                    continue
                if tid:
                    existing_ids.add(tid)
                tasks_kept += 1
            kept.append(line)

        if saw_tasks and tasks_kept == 0:
            return "", skipped
        return "\n".join(kept).strip(), skipped

    def _enqueue_exec_blocks(
        self,
        exec_items: Sequence[Any],
        seen_hashes: Set[str],
        source_label: str,
    ) -> int:
        if not exec_items:
            return 0
        from mxy.tasks.ExecQueueStore import ExecQueueStore

        store = ExecQueueStore(self.paths)
        enqueued_count = 0
        for item in exec_items:
            raw_sig = (
                str(item.get("raw") or item.get("command") or "")
                if isinstance(item, dict)
                else str(item or "")
            )
            b_hash = self._sha256_norm(f"EXEC::{raw_sig}")
            if b_hash in seen_hashes:
                continue
            rec = store.enqueue_block(item, source_label=source_label)
            seen_hashes.add(b_hash)
            enqueued_count += 1
            msg = (
                f"  + Queued [EXEC] {rec['selector']} (cwd={rec['cwd']}) "
                f"from {source_label} — awaiting human run"
            )
            print(msg[: 78])
        return enqueued_count

    def _apply_append_channel(
        self,
        blocks: Dict[str, Any],
        counts: Dict[str, int],
        written_rels: List[str],
        seen_hashes: Set[str],
        source_label: str,
    ) -> Optional[str]:
        if blocks.get("APPEND"):
            from mxy.tasks.AppendDirectiveApplier import AppendDirectiveApplier

            app_cnt, app_rels, app_err = AppendDirectiveApplier.apply_append_entries(
                self.paths, blocks["APPEND"], seen_hashes, source_label=source_label, stager=self.stager
            )
            if app_err is not None:
                return app_err
            counts["APPEND"] += app_cnt
            for r_path in app_rels:
                if r_path not in written_rels:
                    written_rels.append(r_path)
        if blocks.get("MEM"):
            from mxy.tasks.MemDirectiveApplier import MemDirectiveApplier

            return MemDirectiveApplier.apply_mem_channel(
                self.paths, blocks["MEM"], counts, written_rels, seen_hashes, source_label
            )
        return None

    def _resolve_merged_entries(
        self, entries: Sequence[Tuple[str, Path, str]], base_hashes: Optional[Mapping[str, str]] = None, is_file_channel: bool = False
    ) -> Tuple[List[Tuple[str, Path, str]], Optional[str]]:
        b_map = {str(k).strip().lstrip("./"): str(v).strip().lower() for k, v in (base_hashes or {}).items() if v}
        out: List[Tuple[str, Path, str]] = []
        for raw_rel, target_p, body in entries:
            norm_rel = self.paths.format_rel(target_p)
            if target_p.is_file():
                live_txt = target_p.read_text(encoding="utf-8", errors="replace")
                staged = self.merger.consume_staged_merge(norm_rel, live_txt)
                if staged is not None:
                    out.append((raw_rel, target_p, staged))
                    continue
                if is_file_channel and norm_rel in b_map and not GitThreeWayMerger.compute_sha256(live_txt).startswith(b_map[norm_rel]):
                    m_res = self.merger.merge_file_write(norm_rel, target_p, body, b_map[norm_rel], stage_result=False)
                    if m_res.get("ok"):
                        out.append((raw_rel, target_p, m_res["content"]))
                        continue
                    if m_res.get("status") in ("conflict", "validation_failed"):
                        return [], str(m_res.get("error") or f"HTTP 409 merge conflict in {norm_rel}.")
            out.append((raw_rel, target_p, body))
        return out, None

    def apply_blocks(
        self,
        blocks: Dict[str, Any],
        targets: Dict[str, Path],
        state: Dict[str, Any],
        source_label: str,
    ) -> Tuple[Dict[str, int], List[str], Optional[str]]:
        """Write [FILE]/[FILE_PART]/[PATCH]/[APPEND]/[MEM]/[RFQ]/[JSON], upsert contacts, and append ledgers."""
        counts = {
            "FILE": 0, "PATCH": 0, "APPEND": 0, "MEM": 0, "RFQ": 0, "JSON": 0,
            "TODO": 0, "REM": 0, "ADD": 0, "EXEC": 0, "ATTACH": len(blocks.get("ATTACH") or []),
        }
        written_rels: List[str] = []
        seen_hashes = set(state.setdefault("ingested_block_hashes", []))
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        b_hashes = blocks.get("BASE_HASHES") if isinstance(blocks.get("BASE_HASHES"), Mapping) else None

        pre_resolved_patches = blocks.get("RESOLVED_PATCH_FILES")
        if pre_resolved_patches is not None:
            resolved_patches, m_err = self._resolve_merged_entries(pre_resolved_patches)
            if m_err is not None:
                return counts, written_rels, m_err
            patch_cnt_val = int(blocks.get("RESOLVED_PATCH_COUNT") or len(blocks.get("PATCH") or []) or len(resolved_patches))
        elif blocks.get("PATCH"):
            raw_patches = list(blocks.get("PATCH") or [])
            resolved_patches, patch_errors = self.resolve_patches(raw_patches, base_hashes=b_hashes)
            if patch_errors:
                return counts, written_rels, str(patch_errors[0].get("message") or "Patch resolution failed.")
            patch_cnt_val = len(raw_patches)
        else:
            resolved_patches, patch_cnt_val = [], 0

        if blocks.get("FILE_PART"):
            p_cnt, p_rels, p_err = self.stager.stage_or_assemble_parts(blocks["FILE_PART"], source_label)
            if p_err is not None:
                return counts, written_rels, p_err
            counts["FILE"] += p_cnt
            written_rels.extend(p_rels)

        if blocks.get("FILE"):
            eff_files, fm_err = self._resolve_merged_entries(blocks["FILE"], base_hashes=b_hashes, is_file_channel=True)
            if fm_err is not None:
                return counts, written_rels, fm_err
            f_cnt, f_rels = self.stager.write_files(eff_files, source_label)
            counts["FILE"] += f_cnt
            written_rels.extend(f_rels)

        if resolved_patches:
            pf_cnt, pf_rels = self.stager.write_files(resolved_patches, f"{source_label} [PATCH]")
            counts["FILE"] += pf_cnt
            counts["PATCH"] += patch_cnt_val
            for r_path in pf_rels:
                if r_path not in written_rels:
                    written_rels.append(r_path)

        append_err = self._apply_append_channel(blocks, counts, written_rels, seen_hashes, source_label)
        if append_err is not None:
            return counts, written_rels, append_err

        rfq_raw_blocks = list(blocks.get("JSON") or blocks.get("RFQ") or [])
        if rfq_raw_blocks:
            json_blocks: List[str] = []
            merged_contacts: List[Dict[str, Any]] = []
            merged_facts: List[Dict[str, Any]] = []
            resolved_json_proj = self.paths.domain_project

            for raw_j in rfq_raw_blocks:
                parsed_obj = json.loads(raw_j)
                if isinstance(parsed_obj, dict):
                    explicit_slug = str(parsed_obj.get("project_slug") or "").strip()
                    eff_slug = explicit_slug or self.paths.domain_project
                    resolved_json_proj = eff_slug
                    if not explicit_slug:
                        parsed_obj = {"project_slug": eff_slug, **parsed_obj}
                    sanitized_obj, c_rels, c_err = self.forward_rfq_contact_updates(parsed_obj, eff_slug)
                    if c_err is not None:
                        return counts, written_rels, c_err
                    for r_path in c_rels:
                        if r_path not in written_rels:
                            written_rels.append(r_path)
                    if isinstance(sanitized_obj.get("contacts_to_upsert"), list):
                        merged_contacts.extend(sanitized_obj["contacts_to_upsert"])
                    if isinstance(sanitized_obj.get("facts_extracted"), list):
                        merged_facts.extend(sanitized_obj["facts_extracted"])
                    json_blocks.append(json.dumps(sanitized_obj, indent=2, ensure_ascii=False))
                else:
                    json_blocks.append(raw_j)

            default_domain_json = (self.paths.domain_rfq_dir / "draft_output.json").resolve()
            effective_json_target = targets.get("RFQ") or targets["JSON"]
            if effective_json_target.resolve() == default_domain_json and resolved_json_proj != self.paths.domain_project:
                effective_json_target = (self.paths.projects_root / resolved_json_proj / "data" / "mail" / "draft_output.json").resolve()

            if self.stager.write_draft_json(json_blocks, effective_json_target, source_label):
                counts["JSON"] = counts["RFQ"] = len(rfq_raw_blocks)
                if (merged_contacts or merged_facts) and effective_json_target.is_file():
                    disk_obj = json.loads(effective_json_target.read_text(encoding="utf-8"))
                    if isinstance(disk_obj, dict):
                        mutated_disk = False
                        if merged_contacts and "contacts_to_upsert" not in disk_obj:
                            disk_obj["contacts_to_upsert"] = merged_contacts
                            mutated_disk = True
                        if merged_facts and "facts_extracted" not in disk_obj:
                            disk_obj["facts_extracted"] = merged_facts
                            mutated_disk = True
                        if mutated_disk:
                            tmp_j = effective_json_target.with_suffix(".json.tmp")
                            tmp_j.write_text(json.dumps(disk_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                            tmp_j.replace(effective_json_target)
                rel_j = self.paths.format_rel(effective_json_target)
                if rel_j not in written_rels:
                    written_rels.append(rel_j)

        existing_todo_ids = self.scheduler.get_existing_task_ids(targets["TODO"])
        for kind in self.APPEND_TAGS:
            items = blocks.get(kind, [])
            if not items:
                continue
            target_path = targets[kind]
            self._ensure_header(target_path, kind)
            existing_text = target_path.read_text(encoding="utf-8-sig", errors="replace")
            existing_norm = " ".join(self.validator.unescape_brackets(existing_text).split())

            if kind == "ADD":
                file_max_d, cur_max_seg = self.numberer.get_counters(existing_text)
                m_add_ver = re.search(r"_v([0-9]+)(?:_|\.)", target_path.name, re.IGNORECASE)
                add_ver = int(m_add_ver.group(1)) if m_add_ver else None
                cur_max_d = max(file_max_d, self.paths.detect_highest_delta_id(active_ver=add_ver, default_prior_d=self.numberer.default_prior_d))
            else:
                cur_max_d, cur_max_seg = 0, 0
            appended_chunks: List[str] = []

            for raw_block in items:
                block_text = self.validator.unescape_brackets(raw_block).strip()
                b_hash = self._sha256_norm(f"{kind}::{block_text}")
                if b_hash in seen_hashes:
                    continue
                if kind == "ADD":
                    prior_d = cur_max_d
                    block_text, cur_max_d, cur_max_seg, _ = self.numberer.assign_ids(block_text, cur_max_d, cur_max_seg)
                    if cur_max_d > prior_d:
                        print(f"  + Auto-numbered [ADD] deltas [D{prior_d + 1}]..[D{cur_max_d}] (Segment {cur_max_seg}) for {target_path.name}")
                block_norm = " ".join(block_text.split())
                if len(block_norm) > 25 and block_norm in existing_norm:
                    seen_hashes.add(b_hash)
                    continue
                if kind == "TODO":
                    filtered, skipped = self._filter_duplicate_todos(block_text, existing_todo_ids)
                    if skipped:
                        print(f"  i Skipped {len(skipped)} existing task ID(s) in {target_path.name}: {', '.join(skipped)}")
                    if not filtered:
                        seen_hashes.add(b_hash)
                        continue
                    block_text = filtered

                if not block_text.lstrip().startswith("#"):
                    hdr = {"TODO": f"### Logged Action Items ({stamp})", "REM": f"## Playbook Entry ({stamp})", "ADD": f"## ADDENDUM SEGMENT {max(1, cur_max_seg)} ({stamp})"}[kind]
                    formatted = f"{hdr}\n\n{block_text}\n"
                else:
                    formatted = f"{block_text}\n"
                appended_chunks.append(formatted)
                seen_hashes.add(b_hash)
                counts[kind] += 1

            if appended_chunks:
                sep = "" if existing_text.endswith("\n\n") else ("\n" if existing_text.endswith("\n") else "\n\n")
                with target_path.open("a", encoding="utf-8") as fh:
                    fh.write(sep + "\n".join(appended_chunks) + "\n")
                print(f"  + Appended {counts[kind]} [{kind}] block(s) from {source_label} -> {target_path.name}")
            else:
                print(f"  i All [{kind}] content in {source_label} already in {target_path.name}.")

        counts["EXEC"] = self._enqueue_exec_blocks(blocks.get("EXEC") or [], seen_hashes, source_label)
        cp_spec = blocks.get("CHECKPOINT")
        if isinstance(cp_spec, Mapping) and written_rels:
            cp_res = self.merger.record_checkpoint(
                str(cp_spec.get("sprint_id") or "sprint"), str(cp_spec.get("batch_id") or "batch"),
                written_files=written_rels, message=str(cp_spec.get("message") or ""),
            )
            if cp_res.get("ok"):
                state["last_checkpoint_ref"] = cp_res["ref"]
        state["ingested_block_hashes"] = sorted(seen_hashes)
        self._notify_sprint_state_ledger(blocks, written_rels, source_label)
        return counts, written_rels, None

    def infer_rfq_project_for_target(self, json_target: Path) -> str:
        """Infer RFQ <project> slug from <projects_root>/<project>/data/mail/... when possible."""
        try:
            rel = json_target.resolve().relative_to(self.paths.projects_root)
            if len(rel.parts) >= 3 and rel.parts[1] == "data" and rel.parts[2] in ("mail", "rfq"):
                return rel.parts[0]
        except ValueError:
            pass
        return self.paths.domain_project

    def build_rfq_draft_argv(
        self,
        dispatch_script: Path,
        json_target: Path,
        overwrite_drafts: bool = False,
        project_slug: Optional[str] = None,
    ) -> List[str]:
        """Build v6.1 positional argv for mail/bin/dispatch_rfqs.py <project> draft <file>."""
        effective_project = (project_slug or self.infer_rfq_project_for_target(json_target)).strip()
        cmd = [
            sys.executable,
            str(dispatch_script),
            "--projects-root",
            str(self.paths.projects_root),
        ]
        canonical_rfq_dir = (
            self.paths.projects_root / effective_project / "data" / "mail"
        ).resolve()
        if (
            effective_project == self.paths.domain_project
            and self.paths.domain_rfq_dir.resolve() != canonical_rfq_dir
        ):
            cmd.extend(["--data-dir", str(self.paths.domain_rfq_dir)])
        cmd.extend([effective_project, "draft", str(json_target)])
        if overwrite_drafts:
            cmd.append("--overwrite")
        return cmd

    def run_rfq_draft_command(
        self,
        json_target: Path,
        overwrite_drafts: bool = False,
        project_slug: Optional[str] = None,
    ) -> int:
        """Invoke mail/bin/dispatch_rfqs.py <project> draft to stage Gmail reply drafts."""
        dispatch_script = self.paths.rfq_project_root / "bin" / "dispatch_rfqs.py"
        if not dispatch_script.exists():
            print(f"  [ERROR] dispatch_rfqs.py not found at {dispatch_script}", file=sys.stderr)
            return 1
        if not json_target.exists():
            print(f"  [ERROR] Draft JSON file not found at {json_target}", file=sys.stderr)
            return 1

        cmd = self.build_rfq_draft_argv(
            dispatch_script,
            json_target,
            overwrite_drafts=overwrite_drafts,
            project_slug=project_slug,
        )
        print(f"  > Staging Gmail reply drafts via: {' '.join(cmd)}")
        res = subprocess.run(cmd, env=os.environ.copy(), check=False)
        return res.returncode
