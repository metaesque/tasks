"""Stateless idempotent batch-queue merger for SprintStateLedger [SPRINT_UPDATE] mutations."""

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set

from .BatchEntropyCalibrator import BatchEntropyCalibrator


class SprintUpdateMerger:
    """Applies idempotent, case-insensitive [SPRINT_UPDATE] mutations onto a sprint ledger."""

    @classmethod
    def dedupe_ledger_batches(
        cls,
        raw_batches: Iterable[Any],
        normalize_rel_list_fn: Callable[[Any], List[str]],
    ) -> List[Dict[str, Any]]:
        """Deduplicate ledger batch entries by case-insensitive batch ID while merging expected_files."""
        batches: List[Dict[str, Any]] = []
        idx_by_low: Dict[str, int] = {}
        for raw_b in raw_batches or ():
            if not isinstance(raw_b, dict):
                continue
            b_low = str(raw_b.get("id") or "").strip().lower()
            if b_low and b_low in idx_by_low:
                ex_b = batches[idx_by_low[b_low]]
                ex_files = list(ex_b.get("expected_files") or [])
                for f_rel in normalize_rel_list_fn(raw_b.get("expected_files")):
                    if f_rel not in ex_files:
                        ex_files.append(f_rel)
                ex_b["expected_files"] = ex_files
                continue
            if b_low:
                idx_by_low[b_low] = len(batches)
            batches.append(raw_b)
        return batches

    @classmethod
    def compute_split_sizing_meta(
        cls,
        paths: Any,
        current_batch: Mapping[str, Any],
        inserted_batches: Iterable[Mapping[str, Any]],
    ) -> Dict[str, Any]:
        """Compute K-leaf count and verified tail-batch sizing metadata for split_current."""
        ins_list = [dict(b) for b in inserted_batches if isinstance(b, Mapping)]
        k_leaf_count = 1 + len(ins_list)
        if paths is None or not ins_list:
            return {
                "k_leaf_count": k_leaf_count,
                "degenerate_two_way": False,
                "tail_verified_lines": 0,
                "tail_estimated_bytes": 0,
                "tail_entropy_tier": None,
            }
        cur_files = [str(f) for f in (current_batch.get("expected_files") or [])]
        cur_gear = str(current_batch.get("gear") or "MED")
        cur_id = str(current_batch.get("id") or "B1")
        _ok, eval_meta = BatchEntropyCalibrator.evaluate_split_current(
            paths, cur_files, ins_list, gear=cur_gear, current_id=cur_id
        )
        tail = ins_list[-1]
        tail_rels = [str(f) for f in (tail.get("expected_files") or [])]
        tail_entries = BatchEntropyCalibrator.inspect_paths_for_split(paths, tail_rels)
        tail_profile = BatchEntropyCalibrator.calibrate_batch(
            tail_entries, gear=str(tail.get("gear") or cur_gear)
        )
        return {
            "k_leaf_count": k_leaf_count,
            "degenerate_two_way": bool(eval_meta.get("degenerate_two_way")),
            "tail_batch_id": str(tail.get("id") or ""),
            "tail_file_count": len(tail_rels),
            "tail_verified_lines": sum(int(e.get("lines") or 0) for e in tail_entries),
            "tail_estimated_bytes": int(tail_profile.get("estimated_output_bytes") or 0),
            "tail_entropy_tier": str(tail_profile.get("entropy_tier") or ""),
        }

    @classmethod
    def apply_split_current(
        cls,
        batches: List[Dict[str, Any]],
        cur_idx: int,
        update_payload: Mapping[str, Any],
        normalize_rel_list_fn: Callable[[Any], List[str]],
        normalize_batch_fn: Callable[..., Dict[str, Any]],
        ensure_baseline_fn: Callable[..., None],
        paths: Optional[Any] = None,
    ) -> List[Dict[str, Any]]:
        """Merge split_current rescope and novel insert_batches idempotently by case-insensitive ID."""
        idx_by_low = {str(b.get("id") or "").strip().lower(): i for i, b in enumerate(batches)}
        cur_raw = update_payload.get("current_batch")
        cur_patch = dict(cur_raw) if isinstance(cur_raw, Mapping) else {}
        cur_id_low = str(cur_patch.get("id") or "").strip().lower()
        t_idx = idx_by_low[cur_id_low] if cur_id_low in idx_by_low else min(cur_idx, len(batches) - 1)
        eff_cur_low = cur_id_low or str(batches[t_idx].get("id") or "").strip().lower()

        cur_exp = normalize_rel_list_fn(
            cur_patch.get("expected_files")
            if "expected_files" in cur_patch
            else batches[t_idx].get("expected_files")
        )
        raw_insert = list(update_payload.get("insert_batches") or update_payload.get("batches") or [])
        filtered_ins: List[Mapping[str, Any]] = []
        for rb in raw_insert:
            if not isinstance(rb, Mapping):
                continue
            if str(rb.get("id") or "").strip().lower() == eff_cur_low:
                for f_rel in normalize_rel_list_fn(rb.get("expected_files")):
                    if f_rel not in cur_exp:
                        cur_exp.append(f_rel)
                for key in ("title", "gear", "run_tests", "prompt"):
                    if key not in cur_patch and key in rb:
                        cur_patch[key] = rb[key]
            else:
                filtered_ins.append(rb)

        cur_patch["expected_files"] = cur_exp
        if cur_id_low in idx_by_low:
            cur_patch["id"] = batches[t_idx]["id"]
        updated_cur = normalize_batch_fn(cur_patch, t_idx, existing=batches[t_idx])
        updated_cur["status"] = batches[t_idx].get("status") or "IN_PROGRESS"
        ensure_baseline_fn(updated_cur, force_reset=False)

        idx_by_low = {str(b.get("id") or "").strip().lower(): i for i, b in enumerate(batches)}
        novel_ins: List[Dict[str, Any]] = []
        effective_ins: List[Dict[str, Any]] = []
        seen_new: Set[str] = set()
        batches[t_idx] = updated_cur
        for i, rb in enumerate(filtered_ins):
            rb_low = str(rb.get("id") or "").strip().lower()
            if rb_low in idx_by_low:
                ex_i = idx_by_low[rb_low]
                merged_ex = normalize_batch_fn(rb, ex_i, existing=batches[ex_i])
                merged_ex["id"] = batches[ex_i]["id"]
                ensure_baseline_fn(merged_ex, force_reset=False, mark_started=False)
                batches[ex_i] = merged_ex
                effective_ins.append(merged_ex)
            elif rb_low and rb_low not in seen_new:
                seen_new.add(rb_low)
                ins_b = normalize_batch_fn(rb, i)
                ensure_baseline_fn(ins_b, force_reset=False, mark_started=False)
                novel_ins.append(ins_b)
                effective_ins.append(ins_b)

        sizing_meta = cls.compute_split_sizing_meta(paths, updated_cur, effective_ins)
        updated_cur["k_leaf_count"] = sizing_meta["k_leaf_count"]
        batches[t_idx] = updated_cur
        batches[t_idx + 1 : t_idx + 1] = novel_ins
        return batches

    @classmethod
    def apply_queue_op(
        cls,
        op: str,
        batches: List[Dict[str, Any]],
        cur_idx: int,
        raw_insert: Iterable[Any],
        normalize_batch_fn: Callable[..., Dict[str, Any]],
        ensure_baseline_fn: Callable[..., None],
    ) -> List[Dict[str, Any]]:
        """Apply insert_next, append, or replace_remaining without duplicating batch IDs."""
        base_list = batches[:cur_idx] if op == "replace_remaining" else list(batches)
        base_map = {str(b.get("id") or "").strip().lower(): i for i, b in enumerate(base_list)}
        prev_map = {str(b.get("id") or "").strip().lower(): b for b in batches}
        novel_list: List[Dict[str, Any]] = []
        for i, rb in enumerate(raw_insert or ()):
            if not isinstance(rb, Mapping):
                continue
            rb_low = str(rb.get("id") or "").strip().lower()
            if rb_low in base_map and base_map[rb_low] >= 0:
                ex_i = base_map[rb_low]
                base_list[ex_i] = normalize_batch_fn(rb, ex_i, existing=base_list[ex_i])
                ensure_baseline_fn(base_list[ex_i], force_reset=False, mark_started=False)
            elif rb_low not in base_map:
                ins_b = normalize_batch_fn(rb, i, existing=prev_map.get(rb_low))
                ensure_baseline_fn(ins_b, force_reset=False, mark_started=False)
                novel_list.append(ins_b)
                base_map[rb_low] = -1
        if op == "insert_next":
            ins_at = min(cur_idx + 1, len(base_list))
            base_list[ins_at:ins_at] = novel_list
        else:
            base_list.extend(novel_list)
        if op == "replace_remaining" and cur_idx < len(base_list):
            ensure_baseline_fn(base_list[cur_idx], force_reset=False)
        return base_list

    @classmethod
    def apply_to_ledger(
        cls,
        ledger_mgr: Any,
        ledger: Dict[str, Any],
        update_payload: Mapping[str, Any],
    ) -> Dict[str, Any]:
        """Mutate ledger batches and manual_actions in place for update_payload and return ledger."""
        op = str(update_payload.get("op") or "").strip().lower()
        batches = cls.dedupe_ledger_batches(ledger.get("batches") or [], ledger_mgr._normalize_rel_list)
        cur_idx = max(0, min(int(ledger.get("current_batch_index") or 0), len(batches)))
        raw_insert = list(update_payload.get("insert_batches") or update_payload.get("batches") or [])
        mgr_paths = getattr(ledger_mgr, "paths", None)

        if op == "split_current" and batches:
            pre_idx = min(cur_idx, len(batches) - 1)
            batches = cls.apply_split_current(
                batches,
                cur_idx,
                update_payload,
                ledger_mgr._normalize_rel_list,
                ledger_mgr._normalize_batch_entry,
                ledger_mgr._ensure_batch_baseline,
                paths=mgr_paths,
            )
            cur_id_low = str((update_payload.get("current_batch") or {}).get("id") or "").strip().lower()
            res_idx = next(
                (i for i, b in enumerate(batches) if str(b.get("id") or "").strip().lower() == cur_id_low),
                pre_idx,
            )
            ins_ids = {
                str(rb.get("id") or "").strip().lower()
                for rb in raw_insert
                if isinstance(rb, Mapping)
                and str(rb.get("id") or "").strip().lower() != str(batches[res_idx].get("id") or "").strip().lower()
            }
            ins_entries = [b for b in batches if str(b.get("id") or "").strip().lower() in ins_ids]
            ledger["last_split_meta"] = cls.compute_split_sizing_meta(
                mgr_paths, batches[res_idx], ins_entries
            )
        elif op in ("insert_next", "append", "replace_remaining"):
            batches = cls.apply_queue_op(
                op,
                batches,
                cur_idx,
                raw_insert,
                ledger_mgr._normalize_batch_entry,
                ledger_mgr._ensure_batch_baseline,
            )

        extra_actions = update_payload.get("append_manual_actions")
        if isinstance(extra_actions, list) and extra_actions:
            existing_actions = list(ledger.get("manual_actions") or [])
            for item in extra_actions:
                if item not in existing_actions:
                    existing_actions.append(item)
            ledger["manual_actions"] = existing_actions

        ledger["batches"] = batches
        return ledger
