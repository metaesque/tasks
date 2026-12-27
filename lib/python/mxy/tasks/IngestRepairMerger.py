"""Quarantine PATCH hunk merger, >12 KB new-file repair converter, & claim sync."""

import dataclasses
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .BridgePostApplyFinalizer import BridgePostApplyFinalizer
from .BridgeSecurityGateInspector import BridgeSecurityGateInspector
from .BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .CaptureParser import CaptureParser
from .CodeValidator import CodeValidator
from .FileAttributionLedger import FileAttributionLedger
from .OoGranularityVerifier import OoGranularityVerifier
from .PatchFormatRegistry import PatchFormatRegistry
from .ProjectLocalCapResolver import ProjectLocalCapResolver
from .QuarantineManager import QuarantineManager
from .SprintStateLedger import SprintStateLedger
from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspacePaths import WorkspacePaths

_FILE_BLOCK_RE = re.compile(
    r"^\[FILE:([^\]\n]+?)\][ \t]*\n([\s\S]*?)^\[/FILE(?::[^\n\]]+)?\][ \t]*$",
    re.MULTILINE,
)
_PATCH_BLOCK_RE = re.compile(
    r"^\[PATCH:([^\]\n]+?)\][ \t]*\n([\s\S]*?)^\[/PATCH(?::[^\n\]]+)?\][ \t]*$",
    re.MULTILINE,
)
_MODE_B_TAG_RE = re.compile(
    r"^\[(?:FILE|PATCH|APPEND|TODO|REM|ADD|JSON|RFQ|ATTACH|SPRINT|SPRINT_UPDATE|READ|PROBE|EXEC|MEM)\b",
    re.MULTILINE,
)


class IngestRepairMerger:
    """Merges quarantined PATCH shards, converts >12 KB new files, & clears claims."""

    PATCH_THRESHOLD_BYTES = 12 * 1024
    ACTIVE_HUNKS_KEY = "active_patch_hunks"
    HARD_OO_LINE_BACKSTOP = 1100
    _LOCK = threading.RLock()
    _CREATED_BY_SCOPE: Dict[Tuple[str, str], Set[str]] = {}
    _BATCH_DIGESTS: Dict[Tuple[str, str, str], Set[str]] = {}

    @staticmethod
    def _countLines(source_text: str) -> int:
        norm = source_text.replace("\r\n", "\n").replace("\r", "\n")
        return 0 if not norm else (norm.count("\n") if norm.endswith("\n") else norm.count("\n") + 1)

    @classmethod
    def _resolveScopeKeys(
        cls, paths: WorkspacePaths, opts: Mapping[str, Any]
    ) -> Tuple[List[str], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Resolve active tracking scope keys, active ledger, and active batch."""
        mgr = SprintStateLedger(paths)
        req_sid = str(opts.get("sprint_id") or "").strip() or None
        req_bid = str(opts.get("batch_id") or "").strip() or None
        eff_sess = str(opts.get("eff_sess") or opts.get("origin_session_id") or "").strip() or None
        tab_id, c_scope = opts.get("origin_tab_id"), str(opts.get("origin_chat_scope") or "").strip() or None
        ledger = mgr.resolve_active_ledger(sprint_id=req_sid, session_id=eff_sess, tab_id=tab_id, chat_scope=c_scope)
        cur_batch: Optional[Dict[str, Any]] = None
        eff_sid, eff_bid = req_sid, req_bid
        if isinstance(ledger, dict) and ledger.get("status") not in mgr.TERMINAL_SPRINT_STATUSES:
            eff_sid = str(ledger.get("sprint_id") or eff_sid or "").strip() or None
            batches = ledger.get("batches") or []
            if req_bid:
                cur_batch = next((b for b in batches if isinstance(b, dict) and b.get("id") == req_bid), None)
            if cur_batch is None and batches:
                cand = batches[max(0, min(int(ledger.get("current_batch_index") or 0), len(batches) - 1))]
                if isinstance(cand, dict) and cand.get("status") not in ("DONE", "SKIPPED"):
                    cur_batch = cand
            if cur_batch is not None and not eff_bid:
                eff_bid = str(cur_batch.get("id") or "").strip() or None
        keys: List[str] = [f"sprint:{eff_sid}:{eff_bid or '_'}"] if eff_sid else []
        if eff_sess:
            keys.append(f"sess:{eff_sess}:{eff_bid or '_'}" if (eff_sid or eff_bid) else f"sess:{eff_sess}:_")
        return keys, ledger, cur_batch

    @classmethod
    def snapshotMissingTargets(
        cls, paths: WorkspacePaths, raw_text: str
    ) -> Set[str]:
        """Return workspace-relative FILE targets in raw_text not yet on disk."""
        missing: Set[str] = set()
        for m in _FILE_BLOCK_RE.finditer(raw_text or ""):
            raw_hdr = m.group(1).strip()
            rel_tok = raw_hdr.split()[0].strip()
            target_p, err = paths.resolve_safe_file_target(rel_tok)
            if err is None and target_p is not None and not target_p.is_file():
                missing.add(paths.format_rel(target_p))
        return missing

    @classmethod
    def isIntraBatchCreated(
        cls, paths: WorkspacePaths, norm_rel: str, opts: Mapping[str, Any]
    ) -> bool:
        """Return True when norm_rel was created inside the active batch."""
        root_k = str(paths.projects_root)
        keys, _ledger, cur_batch = cls._resolveScopeKeys(paths, opts)
        with cls._LOCK:
            if any(norm_rel in cls._CREATED_BY_SCOPE.get((root_k, sk), set()) for sk in keys):
                return True
        if isinstance(cur_batch, dict):
            if norm_rel in (cur_batch.get("created_files") or ()):
                return True
            pre_digests = cur_batch.get("pre_batch_digests")
            has_ext = any(
                isinstance(w, Mapping) and w.get("rel_path") == norm_rel
                for w in (cur_batch.get("external_writes") or ())
            )
            if isinstance(pre_digests, Mapping) and norm_rel in pre_digests:
                return pre_digests.get(norm_rel) is None and has_ext
        return False

    @classmethod
    def trySynthesizePatch(
        cls, disk_src: str, new_src: str, target_p: Path
    ) -> Optional[str]:
        """Synthesize a byte-verified [PATCH] payload when top-level spans align."""
        if not SymbolPatchApplier.supports_path(target_p):
            return None
        sfx = target_p.suffix.lower()
        old_spans, err1 = SymbolPatchApplier.index_symbols(disk_src, sfx, include_call_spans=True)
        new_spans, err2 = SymbolPatchApplier.index_symbols(new_src, sfx, include_call_spans=True)
        if err1 is not None or err2 is not None or not old_spans or not new_spans:
            return None
        old_top = [s for s in old_spans if s.parent_class is None]
        new_top = [s for s in new_spans if s.parent_class is None]
        if not old_top or [s.symbol for s in old_top] != [s.symbol for s in new_top]:
            return None
        norm_old = disk_src.replace("\r\n", "\n").replace("\r", "\n")
        norm_new = new_src.replace("\r\n", "\n").replace("\r", "\n")
        chunks: List[str] = []
        for o_sp, n_sp in zip(old_top, new_top):
            o_slice = norm_old[o_sp.start_char : o_sp.end_char]
            n_slice = norm_new[n_sp.start_char : n_sp.end_char]
            if o_slice != n_slice:
                chunks.append(f"@@ replace {n_sp.symbol}\n{n_slice.strip(chr(10))}")
        if not chunks:
            last_sp = new_top[-1]
            last_slice = norm_new[last_sp.start_char : last_sp.end_char].strip("\n")
            chunks.append(f"@@ replace {last_sp.symbol}\n{last_slice}")
        cand_patch = "\n\n".join(chunks) + "\n"
        patched, p_err = SymbolPatchApplier().apply_patch(norm_old, cand_patch, target_p)
        if p_err is None and patched == norm_new:
            return cand_patch
        return None

    @classmethod
    def commuteBatchBaseHashes(
        cls, paths: WorkspacePaths, base_hashes: Optional[Dict[str, str]],
        candidate_rels: Sequence[str], opts: Mapping[str, Any],
    ) -> Optional[Dict[str, str]]:
        """Refresh base_hashes for attributed writers and intra-batch new files."""
        if not base_hashes:
            return base_hashes
        root_k = str(paths.projects_root)
        keys, ledger, cur_batch = cls._resolveScopeKeys(paths, opts)
        eff_sid = str(opts.get("sprint_id") or (ledger or {}).get("sprint_id") or "").strip() or None
        ff_map, _ = FileAttributionLedger(paths).fast_forward_digests(
            base_hashes, sprint_id=eff_sid, candidate_rels=candidate_rels, preserve_prefix_len=True
        )
        updated = {k: str(v) for k, v in ff_map.items() if v is not None}
        cur_digests = (cur_batch.get("current_digests") or {}) if isinstance(cur_batch, dict) else {}
        ext_shas: Dict[str, Set[str]] = {}
        for ew in (cur_batch.get("external_writes") or ()) if isinstance(cur_batch, dict) else ():
            if isinstance(ew, Mapping) and ew.get("rel_path") and ew.get("sha256"):
                ext_shas.setdefault(str(ew["rel_path"]), set()).add(str(ew["sha256"]).lower()[:12])
        for norm_rel in candidate_rels:
            if norm_rel not in updated or not cls.isIntraBatchCreated(paths, norm_rel, opts):
                continue
            target_p = paths.projects_root / norm_rel
            if not target_p.is_file():
                continue
            given = str(updated[norm_rel] or "").strip().lower()[:12]
            disk = BridgeWorkspaceCatalog.compute_sha12_text(
                target_p.read_text(encoding="utf-8", errors="replace")
            )
            if given == disk:
                continue
            known: Set[str] = set(ext_shas.get(norm_rel, set()))
            if cur_digests.get(norm_rel):
                known.add(str(cur_digests[norm_rel]).lower()[:12])
            with cls._LOCK:
                for sk in keys:
                    known.update(cls._BATCH_DIGESTS.get((root_k, sk, norm_rel), set()))
            if disk in known and (not given or given in known):
                updated[norm_rel] = disk
        return updated

    @classmethod
    def _bootstrapTargetProjects(
        cls, paths: WorkspacePaths, raw_text: str, opts: Mapping[str, Any]
    ) -> List[str]:
        """Create formal dirs for active sprint target_projects on ingest."""
        tag_re = re.compile(r"^\[(?:FILE|PATCH|APPEND):([^\]\n]+?)\]", re.MULTILINE)
        slug_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
        cands = list(dict.fromkeys(
            rel.split("/", 1)[0]
            for m in tag_re.finditer(raw_text or "")
            for rel in [re.sub(r"^(?:\./)+", "", m.group(1).strip().split()[0].strip().replace("\\", "/"))]
            if "/" in rel
        ))
        cands = [p for p in cands if p != "config" and slug_re.match(p)]
        if not cands:
            return []
        _keys, ledger, _cur = cls._resolveScopeKeys(paths, opts)
        if not isinstance(ledger, Mapping) or str(ledger.get("status") or "").upper() in SprintStateLedger.TERMINAL_SPRINT_STATUSES:
            return []
        raw_tp = ledger.get("target_projects") if isinstance(ledger.get("target_projects"), list) else (ledger.get("manifest") or {}).get("target_projects")
        allowed = {str(p).strip().strip("/") for p in (raw_tp or ()) if str(p).strip()}
        created = [p for p in cands if p in allowed and not (paths.projects_root / p).is_symlink()]
        for proj in created:
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (paths.projects_root / proj / sub).mkdir(parents=True, exist_ok=True)
        return created

    @classmethod
    def prepareIngest(
        cls, paths: WorkspacePaths, validator: CodeValidator,
        parser: CaptureParser, raw_text: str, opts: Dict[str, Any],
    ) -> Tuple[str, Dict[str, Any], List[Tuple[str, Path, str]]]:
        """Strip mixed generated docs, bootstrap sprint dirs, and convert repairs."""
        if isinstance(opts.get("base_hashes"), dict):
            opts.setdefault("caller_base_hashes", opts["base_hashes"])
        work_in, stripped_docs = BridgeSecurityGateInspector.strip_mixed_generated_doc_blocks(paths, raw_text or "")
        if stripped_docs:
            opts["stripped_generated_docs"] = stripped_docs
        cls._bootstrapTargetProjects(paths, work_in, opts)
        accepted_files: List[Tuple[str, Path, str]] = []
        touched_rels: List[str] = []

        def _rewrite(match: re.Match[str]) -> str:
            raw_hdr = match.group(1).strip()
            if "PART=" in raw_hdr.upper():
                return match.group(0)
            target_p, err = paths.resolve_safe_file_target(raw_hdr)
            if err is not None or target_p is None or not target_p.is_file():
                return match.group(0)
            norm_rel = paths.format_rel(target_p)
            touched_rels.append(norm_rel)
            if not cls.isIntraBatchCreated(paths, norm_rel, opts):
                return match.group(0)
            raw_body = match.group(2)
            if target_p.stat().st_size < cls.PATCH_THRESHOLD_BYTES and len(raw_body.encode("utf-8")) < cls.PATCH_THRESHOLD_BYTES:
                return match.group(0)
            disk_src = target_p.read_text(encoding="utf-8", errors="replace")
            norm_body, val_err = validator.validate_file_content(norm_rel, target_p, raw_body, baseline_source=disk_src)
            if val_err is not None:
                return match.group(0)
            with cls._LOCK:
                raw_sha12 = BridgeWorkspaceCatalog.compute_sha12_text(norm_body)
                for sk in cls._resolveScopeKeys(paths, opts)[0]:
                    cls._BATCH_DIGESTS.setdefault((str(paths.projects_root), sk, norm_rel), set()).add(raw_sha12)
            synth = cls.trySynthesizePatch(disk_src, norm_body, target_p)
            if synth is not None:
                return f"[PATCH:{norm_rel}]\n{synth}[/PATCH:{norm_rel}]"
            accepted_files.append((norm_rel, target_p, norm_body))
            return ""

        rewritten = _FILE_BLOCK_RE.sub(_rewrite, work_in)
        for pm in _PATCH_BLOCK_RE.finditer(rewritten):
            tp, err = paths.resolve_safe_file_target(pm.group(1).strip())
            if err is None and tp is not None:
                touched_rels.append(paths.format_rel(tp))
        if touched_rels and opts.get("base_hashes"):
            opts["base_hashes"] = cls.commuteBatchBaseHashes(paths, opts["base_hashes"], touched_rels, opts)
        if accepted_files and not _MODE_B_TAG_RE.search(rewritten):
            empty_blocks: Dict[str, List[Any]] = {"FILE": [], "FILE_PART": [], "PATCH": [], "APPEND": []}
            return rewritten, {"ok": True, "errors": [], "error_summary": None, "blocks": empty_blocks, "quarantine_files": [], "raw_patch_blocks": []}, accepted_files
        return rewritten, parser.parse_with_quarantine(rewritten), accepted_files

    @staticmethod
    def _parseTolerantSymbolHunks(raw_patch: str) -> List[Any]:
        """Salvage valid PatchHunk entries from a quarantined PATCH block."""
        direct, err = SymbolPatchApplier.parse_hunks(raw_patch)
        if err is None and direct:
            return list(direct)
        norm = str(raw_patch or "").replace("\r\n", "\n").replace("\r", "\n")
        chunks: List[List[str]] = []
        for ln in norm.split("\n"):
            if ln.strip().startswith("@@"):
                chunks.append([ln])
            elif chunks:
                chunks[-1].append(ln)
        out: List[Any] = []
        for ch in chunks:
            parsed, p_err = SymbolPatchApplier.parse_hunks("\n".join(ch))
            if p_err is None and parsed:
                out.extend(parsed)
        return out

    @classmethod
    def _mergeSymbolPatchText(
        cls, disk_src: str, prior_patch: str, inc_patch: str, target_p: Path
    ) -> Optional[str]:
        """Prepend non-overlapping prior symbol hunks (including __imports__)."""
        new_hunks, n_err = SymbolPatchApplier.parse_hunks(inc_patch)
        if n_err is not None or not new_hunks:
            return None
        old_hunks = cls._parseTolerantSymbolHunks(prior_patch)
        if not old_hunks:
            return None
        applier = SymbolPatchApplier()
        spans, s_err = SymbolPatchApplier.index_symbols(
            disk_src, target_p.suffix.lower(), include_call_spans=True
        )
        if s_err is not None or spans is None:
            return None
        span_by_sym = {s.symbol: s for s in spans}
        new_ops_by_sym: Dict[str, Set[str]] = {}
        for nh in new_hunks:
            new_ops_by_sym.setdefault(nh.symbol, set()).add(nh.op)

        def fmt_hunks(h_list: Sequence[Any]) -> str:
            parts = [
                f"@@ delete {h.symbol}" if h.op == "delete" else f"@@ {h.op} {h.symbol}\n{h.body}"
                for h in h_list
            ]
            return "\n\n".join(parts) + "\n"

        merged_new: List[Any] = list(new_hunks)
        kept_old: List[Any] = []
        for oh in old_hunks:
            if oh.symbol != "__imports__" and oh.symbol not in span_by_sym:
                continue
            if oh.symbol in new_ops_by_sym:
                n_ops = new_ops_by_sym[oh.symbol]
                if (
                    oh.symbol == "__imports__"
                    and oh.op in ("insert_after", "insert_before")
                    and n_ops == {oh.op}
                ):
                    for idx_n, nh in enumerate(merged_new):
                        if nh.symbol == "__imports__" and nh.op == oh.op and oh.body not in nh.body:
                            merged_new[idx_n] = dataclasses.replace(
                                nh, body=f"{oh.body}\n{nh.body}"
                            )
                continue
            osp = span_by_sym.get(oh.symbol)
            encl_hit = False
            if osp is not None:
                for nh in merged_new:
                    nsp = span_by_sym.get(nh.symbol)
                    if nsp is None or osp.symbol == nsp.symbol:
                        continue
                    if (
                        osp.start_char <= nsp.start_char
                        and osp.end_char >= nsp.end_char
                        and oh.op in ("replace", "delete")
                    ) or (
                        nsp.start_char <= osp.start_char
                        and nsp.end_char >= osp.end_char
                        and nh.op in ("replace", "delete")
                    ):
                        encl_hit = True
                        break
            if encl_hit:
                continue
            _, single_err = applier.apply_patch(disk_src, fmt_hunks([oh]), target_p)
            if single_err is not None:
                continue
            _, comb_err = applier.apply_patch(
                disk_src, fmt_hunks([*kept_old, oh, *merged_new]), target_p
            )
            if comb_err is None:
                kept_old.append(oh)

        if not kept_old and merged_new == list(new_hunks):
            return None
        return fmt_hunks([*kept_old, *merged_new])

    @classmethod
    def _mergeGenericPatchText(
        cls, disk_src: str, prior_patch: str, inc_patch: str, target_p: Path
    ) -> Optional[str]:
        """Merge non-overlapping Markdown section or JSON path operations."""
        reg = PatchFormatRegistry()
        sfx = target_p.suffix.lower()
        if sfx in (".md", ".markdown"):
            md_app = reg.markdown_applier
            n_hunks, n_err = md_app.parse_hunks(inc_patch)
            o_hunks, o_err = md_app.parse_hunks(prior_patch)
            if n_err is not None or o_err is not None or not n_hunks or not o_hunks:
                return None
            n_secs = {h.section for h in n_hunks}
            kept = [oh for oh in o_hunks if oh.section not in n_secs]
            if not kept:
                return None
            fmt = lambda hl: "\n\n".join(
                f"@@ delete {h.section}" if h.op == "delete" else f"@@ {h.op} {h.section}\n{h.body}"
                for h in hl
            ) + "\n"
            _, err = md_app.apply_patch(disk_src, fmt([*kept, *n_hunks]), target_p)
            return fmt([*kept, *n_hunks]) if err is None else None
        if sfx == ".json":
            try:
                o_ops, n_ops = json.loads(prior_patch), json.loads(inc_patch)
            except ValueError:
                return None
            if not isinstance(o_ops, list) or not isinstance(n_ops, list):
                return None
            n_paths = {str(op.get("path") or "") for op in n_ops if isinstance(op, Mapping)}
            kept_j = [op for op in o_ops if isinstance(op, Mapping) and str(op.get("path") or "") not in n_paths]
            return (json.dumps([*kept_j, *n_ops], indent=2) + "\n") if kept_j else None
        return None

    @classmethod
    def _loadPriorQuarantinePatches(
        cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager, validator: CodeValidator
    ) -> Dict[str, str]:
        """Collect prior quarantined PATCH payloads by normalized rel_path."""
        q_paths = quarantine_mgr.paths
        q_dir = q_paths.quarantine_dir
        out: Dict[str, str] = {}
        raw_cap = q_paths.quarantine_raw_capture_path
        if raw_cap.is_file():
            cap_res = CaptureParser(paths, validator).parse_with_quarantine(
                raw_cap.read_text(encoding="utf-8", errors="replace")
            )
            grouped: Dict[str, List[str]] = {}
            for item in cap_res.get("raw_patch_blocks") or ():
                rel_k = str(item.get("rel_path") or "").strip()
                if rel_k and item.get("content"):
                    grouped.setdefault(rel_k, []).append(str(item["content"]).rstrip("\n"))
            for rel_k, parts in grouped.items():
                out[rel_k] = "\n\n".join(parts) + "\n"
        pb_dir = q_dir / QuarantineManager.PATCH_BLOCKS_DIRNAME
        if pb_dir.is_dir():
            for fp in sorted(pb_dir.glob("*.json")):
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                    if isinstance(rec, Mapping) and rec.get("rel_path") and rec.get("content"):
                        out[str(rec["rel_path"])] = str(rec["content"])
                except (OSError, ValueError):
                    continue
        manifest_p = q_dir / QuarantineManager.MANIFEST_FILENAME
        if manifest_p.is_file():
            try:
                man = json.loads(manifest_p.read_text(encoding="utf-8"))
                saved = man.get(cls.ACTIVE_HUNKS_KEY) if isinstance(man, Mapping) else None
                if isinstance(saved, Mapping):
                    for rel_k, body_v in saved.items():
                        if isinstance(rel_k, str) and isinstance(body_v, str) and body_v.strip():
                            out[rel_k] = body_v
            except (OSError, ValueError):
                pass
        return out

    @classmethod
    def prepareOverlay(
        cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager,
        validator: CodeValidator, raw_text: str, opts: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Merge quarantined non-overlapping PATCH hunks & run quarantine overlay."""
        parser = CaptureParser(paths, validator)
        work_text, parse_res, accepted_files = cls.prepareIngest(paths, validator, parser, raw_text, opts)
        q_paths, q_dir = quarantine_mgr.paths, quarantine_mgr.paths.quarantine_dir
        prior_patches = cls._loadPriorQuarantinePatches(paths, quarantine_mgr, validator)
        updated_hunks: Dict[str, str] = dict(prior_patches)

        if prior_patches and _PATCH_BLOCK_RE.search(work_text):
            def _merge_block(match: re.Match[str]) -> str:
                target_p, err = paths.resolve_safe_file_target(match.group(1).strip())
                if err is not None or target_p is None or not target_p.is_file():
                    return match.group(0)
                norm_rel, inc_txt = paths.format_rel(target_p), match.group(2)
                prior_txt = prior_patches.get(norm_rel)
                if not prior_txt:
                    updated_hunks[norm_rel] = inc_txt
                    return match.group(0)
                disk_src = target_p.read_text(encoding="utf-8", errors="replace")
                merged = (
                    cls._mergeSymbolPatchText(disk_src, prior_txt, inc_txt, target_p)
                    if SymbolPatchApplier.supports_path(target_p)
                    else cls._mergeGenericPatchText(disk_src, prior_txt, inc_txt, target_p)
                )
                eff_txt = merged if merged is not None else inc_txt
                updated_hunks[norm_rel] = eff_txt
                return f"[PATCH:{norm_rel}]\n{eff_txt.rstrip(chr(10))}\n[/PATCH:{norm_rel}]"

            merged_work = _PATCH_BLOCK_RE.sub(_merge_block, work_text)
            if merged_work != work_text:
                work_text = merged_work
                parse_res = parser.parse_with_quarantine(work_text)

        if accepted_files:
            q_files_dir = q_paths.quarantine_files_dir
            q_files_dir.mkdir(parents=True, exist_ok=True)
            for norm_rel, _tp, norm_body in accepted_files:
                dest_p = (q_files_dir / norm_rel).resolve()
                dest_p.relative_to(q_files_dir.resolve())
                dest_p.parent.mkdir(parents=True, exist_ok=True)
                dest_p.write_text(norm_body, encoding="utf-8")
                updated_hunks.pop(norm_rel, None)
            cls._updateManifestMeta(q_dir, q_paths.quarantine_raw_capture_path, updated_hunks, add_patch_origins=[r for r, _, _ in accepted_files])
            if not _MODE_B_TAG_RE.search(work_text):
                return quarantine_mgr.inspect_and_validate_quarantine()

        inspection = quarantine_mgr.overlay_quarantine_files(work_text, parse_result=parse_res, source_label=opts["source_label"])
        if q_dir.is_dir() and updated_hunks:
            cls._updateManifestMeta(q_dir, q_paths.quarantine_raw_capture_path, updated_hunks)
        return inspection

    @classmethod
    def _updateManifestMeta(
        cls, q_dir: Path, raw_cap_p: Path,
        active_hunks: Mapping[str, str], add_patch_origins: Sequence[str] = (),
    ) -> None:
        manifest_p = q_dir / QuarantineManager.MANIFEST_FILENAME
        data: Dict[str, Any] = {}
        if manifest_p.is_file():
            try:
                loaded = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
        origins = set(data.get("patch_origins") or ())
        origins.update(add_patch_origins)
        data["patch_origins"] = sorted(origins)
        data[cls.ACTIVE_HUNKS_KEY] = dict(active_hunks)
        tmp_p = q_dir / f".{QuarantineManager.MANIFEST_FILENAME}.tmp"
        tmp_p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_p.replace(manifest_p)
        if raw_cap_p.is_file():
            try:
                bump = max(time.time(), raw_cap_p.stat().st_mtime + 0.002)
                os.utime(manifest_p, (bump, bump))
            except OSError:
                pass

    @classmethod
    def syncDoneClaims(
        cls, paths: WorkspacePaths, opts: Mapping[str, Any]
    ) -> int:
        """Clear broker line claims and new-file sets for DONE sprint batches."""
        broker = BridgeSessionAndLeaseRoutes.get_session_broker(
            paths, bridge_cls=opts.get("bridge_cls")
        )
        _keys, ledger, _cur = cls._resolveScopeKeys(paths, opts)
        if not isinstance(ledger, dict):
            return 0
        sid = str(ledger.get("sprint_id") or "").strip()
        c_scope = str(ledger.get("chat_scope") or opts.get("origin_chat_scope") or "").strip() or None
        if not sid:
            return 0
        cleared = 0
        root_k = str(paths.projects_root)
        for batch in ledger.get("batches") or ():
            if isinstance(batch, Mapping) and str(batch.get("status") or "").upper() == "DONE":
                bid = str(batch.get("id") or "").strip() or None
                cleared += broker.clear_batch_claims(sid, chat_scope=c_scope, batch_id=bid)
                if bid:
                    with cls._LOCK:
                        cls._CREATED_BY_SCOPE.pop((root_k, f"sprint:{sid}:{bid}"), None)
        return cleared

    @classmethod
    def finalizeCommit(
        cls, paths: WorkspacePaths, written_rels: Sequence[str],
        pre_missing: Set[str], payload: Dict[str, Any], opts: Dict[str, Any],
    ) -> None:
        """Record intra-batch new files, attributions, base_hashes, & clear claims."""
        root_k = str(paths.projects_root)
        keys, ledger, cur_batch = cls._resolveScopeKeys(paths, opts)
        if opts.get("stripped_generated_docs"):
            payload["stripped_generated_docs"] = list(opts["stripped_generated_docs"])
        newly_created = [r for r in written_rels if r in pre_missing]
        refreshed_hashes = {
            rel: BridgeWorkspaceCatalog.compute_sha12_text(
                (paths.projects_root / rel).read_text(encoding="utf-8", errors="replace")
            )
            for rel in written_rels if (paths.projects_root / rel).is_file()
        }
        if newly_created:
            with cls._LOCK:
                for sk in keys:
                    cls._CREATED_BY_SCOPE.setdefault((root_k, sk), set()).update(newly_created)
            if isinstance(ledger, dict) and isinstance(cur_batch, dict):
                merged_c = sorted({*(cur_batch.get("created_files") or ()), *newly_created})
                if merged_c != cur_batch.get("created_files"):
                    cur_batch["created_files"] = merged_c
                    SprintStateLedger(paths).save_ledger(ledger)
        if refreshed_hashes:
            with cls._LOCK:
                for sk in keys:
                    for rel_k, sha12 in refreshed_hashes.items():
                        cls._BATCH_DIGESTS.setdefault((root_k, sk, rel_k), set()).add(sha12)
            BridgePostApplyFinalizer.record_ingest_attributions_and_baselines(
                paths, written_rels, opts, ledger=ledger, cur_batch=cur_batch
            )
            broker = BridgeSessionAndLeaseRoutes.get_session_broker(paths, bridge_cls=opts.get("bridge_cls"))
            broker.record_committed_writes(
                list(refreshed_hashes.keys()), writer_session_id=opts.get("eff_sess"), tab_id=opts.get("origin_tab_id")
            )
            for key_name in ("base_hashes", "caller_base_hashes"):
                if isinstance(opts.get(key_name), dict):
                    opts[key_name].update(refreshed_hashes)
            payload["refreshed_base_hashes"] = dict(refreshed_hashes)
        cls.syncDoneClaims(paths, opts)

    @staticmethod
    def _deriveTestMirrorRel(norm_rel: str) -> Optional[str]:
        segs = norm_rel.split("/")
        if len(segs) < 3 or segs[1] != "lib" or segs[-1].startswith("Test"):
            return None
        return "/".join([segs[0], "tests", *segs[2:-1], f"Test{segs[-1]}"])

    @staticmethod
    def _parseMethodExcess(msg: str, method_cap: int) -> int:
        m = re.search(r"\b(\d+)\s+(?:physical\s+)?lines?\b", msg or "")
        return max(0, int(m.group(1)) - method_cap) if m else 0

    @classmethod
    def partitionOoViolations(
        cls,
        paths: WorkspacePaths,
        file_entries: Sequence[Tuple[str, Path, str]],
        resolved_patches: Sequence[Tuple[str, Path, str]],
        hard_backstop: int = HARD_OO_LINE_BACKSTOP,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
        """Partition OO violations using binding local caps into <1,100L soft debt vs backstop."""
        t0 = time.perf_counter()
        verifier = OoGranularityVerifier(paths.projects_root)
        cap_resolver = ProjectLocalCapResolver(paths)
        verifiers_by_cap: Dict[Tuple[int, int, int], OoGranularityVerifier] = {
            (verifier.max_class_lines, verifier.max_public_methods, verifier.max_method_lines): verifier
        }
        by_rel = {paths.format_rel(tp): (tp, body) for _, tp, body in [*file_entries, *resolved_patches]}
        soft_debt: List[Dict[str, Any]] = []
        hard_errs: List[Dict[str, Any]] = []
        for norm_rel, (tp, body) in by_rel.items():
            segs, sfx = norm_rel.split("/"), tp.suffix.lower()
            if len(segs) < 3 or segs[1] not in ("lib", "ext") or sfx not in (".py", ".js", ".mjs", ".cjs"):
                continue
            if tp.name == "__init__.py" or tp.name.startswith(".") or verifier.is_synced_common_copy(norm_rel):
                continue
            n_ln = cls._countLines(body)
            line_cap, method_cap, pub_cap = verifier.max_class_lines, verifier.max_method_lines, verifier.max_public_methods
            if norm_rel in verifier.monolith_baselines:
                line_cap = verifier.monolith_baselines[norm_rel] + verifier.monolith_growth_allowance
                v_list = (
                    [{"line": 1, "code": "MONOLITH_RATCHET_EXCEEDED", "message": f"Legacy monolith {norm_rel} grew to {n_ln} lines (max {line_cap})."}]
                    if n_ln > line_cap else []
                )
            else:
                b = cap_resolver.resolveFileBounds(norm_rel, "deep_module", True, line_cap, pub_cap)
                line_cap = int(b["line_ceiling"]) if isinstance(b.get("line_ceiling"), int) else line_cap
                method_cap = int(b["method_line_ceiling"]) if isinstance(b.get("method_line_ceiling"), int) else method_cap
                pub_cap = int(b["method_ceiling"]) if isinstance(b.get("method_ceiling"), int) else pub_cap
                if norm_rel in verifier.legacy_sub750_files:
                    v_list = (
                        [{"line": 1, "code": "FILE_LINE_CEILING_EXCEEDED", "message": f"Existing module {norm_rel} crossed {line_cap}L ({n_ln}L)."}]
                        if n_ln > line_cap else []
                    )
                else:
                    v_key = (line_cap, pub_cap, method_cap)
                    eff_v = verifiers_by_cap.get(v_key) or verifiers_by_cap.setdefault(
                        v_key, OoGranularityVerifier(paths.projects_root, max_class_lines=line_cap, max_public_methods=pub_cap, max_method_lines=method_cap)
                    )
                    v_list = eff_v.inspect_python_file(norm_rel, body) if sfx == ".py" else eff_v.inspect_js_file(norm_rel, body)
            if not v_list:
                continue
            if n_ln >= hard_backstop:
                hard_errs.extend({"channel": "OO", "rel_path": norm_rel, "line": int(v.get("line") or 1), "message": f"[{v['code']}] {v['message']}"} for v in v_list)
                continue
            m_excess = max((cls._parseMethodExcess(str(v.get("message") or ""), method_cap) for v in v_list), default=0)
            codes = list(dict.fromkeys(str(v["code"]) for v in v_list))
            viols = [{"code": str(v["code"]), "line": int(v.get("line") or 1), "message": str(v["message"])} for v in v_list]
            soft_debt.append({
                "rel_path": norm_rel, "file_lines": n_ln, "line_ceiling": line_cap,
                "method_line_ceiling": method_cap, "excess_lines": max(0, n_ln - line_cap, m_excess),
                "codes": codes, "test_mirror_rel": cls._deriveTestMirrorRel(norm_rel), "violations": viols,
                "message": "; ".join(f"[{v['code']}] {v['message']}" for v in viols),
            })
        return soft_debt, hard_errs, int(round((time.perf_counter() - t0) * 1000.0))

    @classmethod
    def verifyOoBounds(
        cls,
        paths: WorkspacePaths,
        file_entries: Sequence[Tuple[str, Path, str]],
        resolved_patches: Sequence[Tuple[str, Path, str]],
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Run <25ms in-memory OoGranularityVerifier checks on changed modules."""
        soft_debt, hard_errs, elapsed_ms = cls.partitionOoViolations(paths, file_entries, resolved_patches)
        errs: List[Dict[str, Any]] = []
        for item in soft_debt:
            for v in item["violations"]:
                errs.append({"channel": "OO", "rel_path": item["rel_path"], "line": v["line"], "message": f"[{v['code']}] {v['message']}"})
        errs.extend(hard_errs)
        return errs, elapsed_ms

    @classmethod
    def listStagedQuarantineFiles(
        cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager, errors: Sequence[Mapping[str, Any]] = (),
    ) -> List[str]:
        """List validated clean files already staged in the active quarantine shard."""
        q_paths = quarantine_mgr.paths
        q_files_dir = q_paths.quarantine_files_dir
        q_prefix = paths.format_rel(q_files_dir).rstrip("/") + "/"
        err_rels: Set[str] = set()
        for err in errors or ():
            if not isinstance(err, Mapping):
                continue
            for key in ("rel_path", "jump_path"):
                raw_p = str(err.get(key) or "").strip().replace("\\", "/")
                if raw_p:
                    err_rels.add(raw_p[len(q_prefix):] if raw_p.startswith(q_prefix) else raw_p)
        staged: Set[str] = set()
        if q_files_dir.is_dir():
            for fp in sorted(q_files_dir.rglob("*")):
                if not fp.is_file() or fp.is_symlink() or QuarantineManager.is_editor_temp_file(fp.name):
                    continue
                rel = fp.relative_to(q_files_dir).as_posix()
                if rel in err_rels:
                    continue
                _, v_err = quarantine_mgr.validator.validate_file_content(
                    rel, paths.projects_root / rel, fp.read_text(encoding="utf-8", errors="replace")
                )
                if v_err is None:
                    staged.add(rel)
        pb_dir = q_paths.quarantine_dir / QuarantineManager.PATCH_BLOCKS_DIRNAME
        if pb_dir.is_dir():
            reg = PatchFormatRegistry(quarantine_mgr.validator)
            for fp in sorted(pb_dir.glob("*.json")):
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                rel = str(rec.get("rel_path") or "").strip() if isinstance(rec, Mapping) else ""
                tp = (paths.projects_root / rel) if rel else None
                if rel and rel not in err_rels and rel not in staged and tp is not None and tp.is_file():
                    _, p_err = reg.apply_patch(tp.read_text(encoding="utf-8", errors="replace"), str(rec.get("content") or ""), tp)
                    if p_err is None:
                        staged.add(rel)
        return sorted(staged)
