"""Entropy-calibrated batch sizing and single-shot K-leaf split planner."""

from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # PromptLoader  # noqa: E402
from .BatchTailCoalescer import BatchTailCoalescer  # noqa: E402
from .PackHeadroomGuard import PackHeadroomGuard  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402


class BatchEntropyCalibrator:
    """Calibrates 80-90% turn-capacity batch budgets and K-leaf split plans."""

    MAX_EXPECTED_FILES = 6
    MAX_EXPECTED_FILES_WITH_CONFIG = 8
    CONFIG_DOC_BONUS_MIN = 3
    CONFIG_DOC_EXTS = (".json", ".md", ".markdown")
    CODE_EXTS = (".py", ".js", ".mjs", ".cjs")
    PATCH_THRESHOLD_BYTES = 12 * 1024
    STREAM_DROP_SPLIT_THRESHOLD = 2
    STREAM_DROP_MIN_KB = 12
    STREAM_DROP_MAX_KB = 15
    STREAM_DROP_ADVISORY_CODE = "CONSECUTIVE_STREAM_DROP_MICRO_BATCH_SPLIT"
    K_LEAF_SPLIT_ADVISORY_CODE = "K_LEAF_SINGLE_SHOT_SPLIT_ADVISORY"
    MAX_BATCH_ID_CHARS = 24
    MAX_AUTO_SPLIT_FILES = 12
    MAX_RUNTIME_BATCHES = 64
    AUTO_SPLIT_HIGH_MAX_BYTES = 25 * 1024
    AUTO_SPLIT_MED_MAX_BYTES = 30 * 1024
    AUTO_SPLIT_MIN_NEW_CLASSES = 2

    @classmethod
    def compute_validator_file_cap(cls, rel_paths: Sequence[str]) -> int:
        """Return 6-file (or 8-file config/doc-weighted) validator ceiling."""
        cfg_cnt = sum(
            1 for p in rel_paths if str(p or "").strip().lower().endswith(cls.CONFIG_DOC_EXTS)
        )
        if cfg_cnt >= cls.CONFIG_DOC_BONUS_MIN:
            return cls.MAX_EXPECTED_FILES_WITH_CONFIG
        return cls.MAX_EXPECTED_FILES

    @staticmethod
    def _derive_test_mirror_rel(rel_path: str) -> Optional[str]:
        """Derive 1:1 s/lib/tests/ TestClass path for a lib module, or None."""
        clean = re.sub(r"^(?:\./)+", "", str(rel_path or "").strip())
        parts = clean.split("/")
        if len(parts) < 3 or parts[1] != "lib":
            return None
        leaf = parts[-1]
        if (
            leaf in ("__init__.py", "index.js")
            or leaf.startswith("Test")
            or ".test." in leaf
        ):
            return None
        return "/".join([parts[0], "tests", *parts[2:-1], f"Test{leaf}"])

    @classmethod
    def _derive_counterpart_rel(cls, rel_path: str) -> Optional[Tuple[str, bool]]:
        """Return (counterpart_rel, is_test_input) for a lib or TestClass path."""
        clean = re.sub(r"^(?:\./)+", "", str(rel_path or "").strip())
        mirror = cls._derive_test_mirror_rel(clean)
        if mirror:
            return mirror, False
        parts = clean.split("/")
        if len(parts) < 3 or parts[1] != "tests":
            return None
        leaf = parts[-1]
        m_test = re.match(r"^Test([A-Za-z0-9_]+)\.(py|js|mjs|cjs)$", leaf)
        if m_test:
            lib_leaf = f"{m_test.group(1)}.{m_test.group(2)}"
            return "/".join([parts[0], "lib", *parts[2:-1], lib_leaf]), True
        m_dot = re.match(r"^([A-Za-z0-9_]+)\.test\.(js|mjs|cjs)$", leaf)
        if m_dot:
            lib_leaf = f"{m_dot.group(1)}.{m_dot.group(2)}"
            return "/".join([parts[0], "lib", *parts[2:-1], lib_leaf]), True
        return None

    @classmethod
    def pair_expected_file_paths(cls, rel_paths: Sequence[str]) -> List[List[str]]:
        """Group expected_files in FIFO order keeping 1:1 (Class, TestClass) pairs."""
        clean_list: List[str] = []
        by_low: Dict[str, str] = {}
        for raw in rel_paths:
            clean = re.sub(r"^(?:\./)+", "", str(raw or "").strip())
            if not clean:
                continue
            low = clean.lower()
            if low not in by_low:
                by_low[low] = clean
                clean_list.append(clean)
        units: List[List[str]] = []
        consumed: set[str] = set()
        for item in clean_list:
            low = item.lower()
            if low in consumed:
                continue
            cp = cls._derive_counterpart_rel(item)
            cp_low = cp[0].lower() if cp else ""
            if cp and cp_low != low and cp_low in by_low and cp_low not in consumed:
                consumed.add(low)
                consumed.add(cp_low)
                partner = by_low[cp_low]
                units.append([partner, item] if cp[1] else [item, partner])
            else:
                consumed.add(low)
                units.append([item])
        return units

    @classmethod
    def partition_auto_split_files(
        cls, rel_paths: Sequence[str], max_per_batch: int = MAX_EXPECTED_FILES,
        max_auto_split: int = MAX_AUTO_SPLIT_FILES
    ) -> Tuple[Optional[List[List[str]]], Optional[str]]:
        """Partition 7..12 expected_files into balanced <=6-file paired chunks."""
        per_cap = max(2, int(max_per_batch or cls.MAX_EXPECTED_FILES))
        split_cap = max(per_cap, int(max_auto_split or cls.MAX_AUTO_SPLIT_FILES))
        units = cls.pair_expected_file_paths(rel_paths)
        total = sum(len(u) for u in units)
        if total > split_cap:
            return (
                None,
                f"Batch has {total} expected_files, exceeding max {split_cap} "
                "for 0-token auto-split.",
            )
        if total <= per_cap:
            return [[p for u in units for p in u]], None
        chunks: List[List[str]] = []
        cur: List[str] = []
        rem_files = total
        rem_buckets = max(2, (total + per_cap - 1) // per_cap)
        for unit in units:
            target = min(per_cap, (len(cur) + rem_files + rem_buckets - 1) // rem_buckets)
            would_exceed = bool(cur) and (len(cur) + len(unit)) > per_cap
            can_close = len(cur) >= target and rem_files <= (rem_buckets - 1) * per_cap
            if would_exceed or (cur and rem_buckets > 1 and can_close):
                chunks.append(cur)
                cur = []
                rem_buckets = max(1, (rem_files + per_cap - 1) // per_cap)
            cur.extend(unit)
            rem_files -= len(unit)
        if cur:
            chunks.append(cur)
        return chunks, None

    @classmethod
    def _mint_auto_split_ids(cls, base_id: str, count: int, reserved_low: set[str]) -> List[str]:
        """Mint collision-free <=24-char lowercase-suffixed sub-batch IDs."""
        stem = str(base_id or "b").strip() or "b"
        minted: List[str] = []
        for idx in range(count):
            letter = chr(ord("a") + (idx % 26))
            sfx = letter if idx < 26 else f"{letter}{(idx // 26) + 1}"
            cand = f"{stem[:max(1, cls.MAX_BATCH_ID_CHARS - len(sfx))]}{sfx}"
            bump = 2
            while cand.lower() in reserved_low:
                alt = f"_{sfx}{bump}"
                cand = f"{stem[:max(1, cls.MAX_BATCH_ID_CHARS - len(alt))]}{alt}"
                bump += 1
            reserved_low.add(cand.lower())
            minted.append(cand)
        return minted

    @classmethod
    def _is_new_lib_class_entry(cls, entry: Mapping[str, Any]) -> bool:
        """Return True when entry represents a brand-new non-test lib code class."""
        if bool(entry.get("exists")):
            return False
        rel = str(entry.get("rel_path") or "").strip()
        low = rel.lower()
        if not rel or not low.endswith(cls.CODE_EXTS) or "/tests/" in f"/{low}":
            return False
        leaf = rel.rsplit("/", 1)[-1]
        return leaf not in ("__init__.py", "index.js") and not leaf.startswith("Test") and ".test." not in leaf

    @classmethod
    def _partition_entropy_chunks(
        cls, paths: WorkspacePaths, files: Sequence[str], gear: str = "MED"
    ) -> Optional[List[List[str]]]:
        """Partition complex >=2 new-class or >25/30 KB batches into paired chunks."""
        entries = cls.inspect_paths_for_split(paths, files)
        if len(entries) < 2:
            return None
        norm_gear = str(gear or "MED").strip().strip("[]").upper() or "MED"
        profile = cls.calibrate_batch(entries, gear=norm_gear)
        new_cls = sum(1 for e in entries if cls._is_new_lib_class_entry(e))
        byte_cap = (
            cls.AUTO_SPLIT_HIGH_MAX_BYTES
            if norm_gear in ("HIGH", "XHIGH")
            else cls.AUTO_SPLIT_MED_MAX_BYTES
        )
        over_new_cls = (
            profile["entropy_tier"] == "complex_file"
            and new_cls >= cls.AUTO_SPLIT_MIN_NEW_CLASSES
        )
        over_bytes = int(profile["estimated_output_bytes"]) > byte_cap
        if not over_new_cls and not over_bytes:
            return None
        units = cls.pair_lib_and_test_units(entries)
        if len(units) < 2:
            return None
        max_files = (
            min(4, cls.MAX_EXPECTED_FILES)
            if profile["entropy_tier"] == "complex_file"
            else cls.compute_validator_file_cap(files)
        )
        max_new_cls = 1 if over_new_cls else cls.MAX_AUTO_SPLIT_FILES
        chunks: List[List[str]] = []
        cur: List[str] = []
        cur_bytes = 0
        cur_new = 0
        for unit in units:
            u_rels = [str(e.get("rel_path") or "") for e in unit]
            u_bytes = sum(cls.estimate_entry_output_bytes(e) for e in unit)
            u_new = sum(1 for e in unit if cls._is_new_lib_class_entry(e))
            cand_rels = [*cur, *u_rels]
            cand_cap = min(max_files, cls.compute_validator_file_cap(cand_rels))
            if cur and (
                len(cand_rels) > cand_cap
                or (cur_bytes + u_bytes) > byte_cap
                or (cur_new + u_new) > max_new_cls
            ):
                chunks.append(cur)
                cur = list(u_rels)
                cur_bytes = u_bytes
                cur_new = u_new
            else:
                cur.extend(u_rels)
                cur_bytes += u_bytes
                cur_new += u_new
        if cur:
            chunks.append(cur)
        return chunks if len(chunks) >= 2 else None

    @classmethod
    def auto_split_batches(
        cls, batches: Sequence[Mapping[str, Any]],
        reserved_ids_lower: Optional[Sequence[str]] = None, label_prefix: str = "[SPRINT] batches",
        paths: Optional[WorkspacePaths] = None
    ) -> Tuple[Optional[List[Dict[str, Any]]], bool, Optional[str]]:
        """Auto-split oversized batches and coalesce trivial < 8 KB tail batches."""
        reserved = {str(s).strip().lower() for s in (reserved_ids_lower or ()) if str(s).strip()}
        for b in batches:
            bid = str(b.get("id") or "").strip().lower()
            if bid:
                reserved.add(bid)
        expanded: List[Dict[str, Any]] = []
        did_split = False
        for idx, raw_b in enumerate(batches, 1):
            batch = dict(raw_b)
            files = [str(p) for p in (batch.get("expected_files") or [])]
            lbl = f"{label_prefix}[{idx}] ({batch.get('id') or idx})"
            if len(files) > cls.MAX_AUTO_SPLIT_FILES:
                return None, False, f"{lbl} 'expected_files' has {len(files)} files, exceeding max {cls.MAX_AUTO_SPLIT_FILES} for 0-token auto-split."
            chunks = cls._partition_entropy_chunks(paths, files, str(batch.get("gear") or "MED")) if paths is not None and len(files) >= 2 else None
            if chunks is None:
                if len(files) <= cls.compute_validator_file_cap(files):
                    expanded.append(batch)
                    continue
                chunks, p_err = cls.partition_auto_split_files(files)
                if p_err is not None or chunks is None:
                    return None, False, f"{lbl}: {p_err}"
            did_split = True
            reserved.discard(str(batch.get("id") or "").strip().lower())
            sub_ids = cls._mint_auto_split_ids(str(batch.get("id") or "b"), len(chunks), reserved)
            base_title = str(batch.get("title") or batch.get("name") or batch.get("id") or "Batch").strip()
            raw_inputs = batch.get("input_files")
            for k, chunk in enumerate(chunks):
                tag = f"({k + 1}/{len(chunks)})"
                sub = {**batch, "id": sub_ids[k], "title": f"{base_title} {tag}", "expected_files": chunk}
                if "name" in batch and isinstance(batch["name"], str):
                    sub["name"] = f"{batch['name'].strip()} {tag}"
                if isinstance(raw_inputs, list):
                    sub["input_files"] = [dict(x) if isinstance(x, Mapping) else x for x in raw_inputs]
                expanded.append(sub)
        expanded, did_coalesce = BatchTailCoalescer.coalesceTailBatches(expanded, paths=paths)
        if len(expanded) > cls.MAX_RUNTIME_BATCHES:
            return None, False, f"{label_prefix} auto-split queue ({len(expanded)}) exceeds max {cls.MAX_RUNTIME_BATCHES}."
        return expanded, (did_split or did_coalesce), None

    @classmethod
    def auto_split_split_current(
        cls, cur_patch: Mapping[str, Any], insert_batches: Sequence[Mapping[str, Any]]
    ) -> Tuple[Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]], bool, Optional[str]]:
        """Auto-split 7..12-file current_batch and insert_batches inside split_current."""
        cur = dict(cur_patch)
        cur_files = [str(p) for p in (cur.get("expected_files") or [])]
        cur_id = str(cur.get("id") or "B1").strip() or "B1"
        cur_lbl = f"[SPRINT_UPDATE] current_batch ({cur_id})"
        reserved = {
            str(b.get("id") or "").strip().lower()
            for b in insert_batches
            if str(b.get("id") or "").strip()
        }
        lead_inserts: List[Dict[str, Any]] = []
        did_split_cur = False
        if len(cur_files) > cls.compute_validator_file_cap(cur_files):
            if len(cur_files) > cls.MAX_AUTO_SPLIT_FILES:
                return (
                    None,
                    False,
                    f"{cur_lbl} 'expected_files' has {len(cur_files)} files, exceeding max "
                    f"{cls.MAX_AUTO_SPLIT_FILES} for 0-token auto-split.",
                )
            chunks, p_err = cls.partition_auto_split_files(cur_files)
            if p_err is not None or chunks is None:
                return None, False, f"{cur_lbl}: {p_err}"
            did_split_cur = True
            sub_ids = cls._mint_auto_split_ids(cur_id, len(chunks), reserved)
            base_title = str(cur.get("title") or cur.get("name") or cur_id).strip()
            cur = {**cur, "id": sub_ids[0], "expected_files": chunks[0]}
            if "title" in cur_patch and isinstance(cur_patch.get("title"), str):
                cur["title"] = f"{base_title} (1/{len(chunks)})"
            if "name" in cur_patch and isinstance(cur_patch.get("name"), str):
                cur["name"] = f"{str(cur_patch['name']).strip()} (1/{len(chunks)})"
            for k in range(1, len(chunks)):
                sub_id = sub_ids[k]
                lead: Dict[str, Any] = {
                    "id": sub_id,
                    "title": f"{base_title} ({k + 1}/{len(chunks)})",
                    "gear": str(cur.get("gear") or "MED"),
                    "expected_files": chunks[k],
                    "run_tests": bool(cur["run_tests"]) if isinstance(cur.get("run_tests"), bool) else True,
                    "prompt": str(
                        cur.get("prompt")
                        or f"Implement auto-split sub-batch {sub_id} ({len(chunks[k])} files) and 1:1 tests."
                    ),
                }
                if "name" in cur_patch and isinstance(cur_patch.get("name"), str):
                    lead["name"] = f"{str(cur_patch['name']).strip()} ({k + 1}/{len(chunks)})"
                for opt_k in ("tier", "model", "post_batch_hook"):
                    if cur.get(opt_k):
                        lead[opt_k] = cur[opt_k]
                if isinstance(cur.get("input_files"), list) and cur["input_files"]:
                    lead["input_files"] = [
                        dict(x) if isinstance(x, Mapping) else x for x in cur["input_files"]
                    ]
                lead_inserts.append(lead)
        else:
            reserved.add(cur_id.lower())
        split_ins, did_split_ins, ins_err = cls.auto_split_batches(
            insert_batches,
            reserved_ids_lower=list(reserved),
            label_prefix="[SPRINT_UPDATE] insert_batches",
        )
        if ins_err is not None or split_ins is None:
            return None, False, ins_err
        return (cur, [*lead_inserts, *split_ins]), (did_split_cur or did_split_ins), None

    @classmethod
    def pair_lib_and_test_units(
        cls, file_entries: Sequence[Mapping[str, Any]]
    ) -> List[List[Dict[str, Any]]]:
        """Group lib modules with matching 1:1 TestClass entries in FIFO order."""
        entries = [dict(e) for e in file_entries]
        by_low = {
            str(e.get("rel_path") or "").lower(): e
            for e in entries
            if str(e.get("rel_path") or "").strip()
        }
        consumed: set[str] = set()
        units: List[List[Dict[str, Any]]] = []
        for entry in entries:
            rel = str(entry.get("rel_path") or "").strip()
            low = rel.lower()
            if not rel or low in consumed:
                continue
            cp = cls._derive_counterpart_rel(rel)
            cp_low = cp[0].lower() if cp else ""
            if cp and cp_low != low and cp_low in by_low and cp_low not in consumed:
                consumed.add(low)
                consumed.add(cp_low)
                partner = by_low[cp_low]
                units.append([partner, entry] if cp[1] else [entry, partner])
            else:
                consumed.add(low)
                units.append([entry])
        return units

    @classmethod
    def estimate_entry_output_bytes(cls, entry: Mapping[str, Any]) -> int:
        """Estimate visible Mode B output bytes for one inspected file entry."""
        rel = str(entry.get("rel_path") or "").strip().lower()
        exists = bool(entry.get("exists"))
        lines = max(0, int(entry.get("lines") or 0))
        sz = max(0, int(entry.get("bytes") or 0))
        must_patch = bool(
            entry.get("mandatory_patch") or entry.get("mode") == "PATCH"
        )
        if not exists:
            if rel.endswith(cls.CONFIG_DOC_EXTS):
                return 2_600
            return 5_200 if "/tests/" in f"/{rel}" else 6_800
        if must_patch:
            return min(7_200, max(2_800, 2_200 + lines * 5))
        if rel.endswith(cls.CONFIG_DOC_EXTS):
            return min(5_000, max(1_800, sz or 2_400))
        return min(9_500, max(3_600, sz or (lines * 36)))

    @classmethod
    def calibrate_batch(
        cls,
        file_entries: Sequence[Mapping[str, Any]],
        gear: str = "MED",
        consecutive_stream_drops: int = 0,
    ) -> Dict[str, Any]:
        """Calibrate 80-90% turn-capacity visible KB and file-count targets."""
        norm_gear = str(gear or "MED").strip().strip("[]").upper() or "MED"
        try:
            drops = (
                0
                if isinstance(consecutive_stream_drops, bool)
                else max(0, int(consecutive_stream_drops or 0))
            )
        except (TypeError, ValueError):
            drops = 0
        rels = [str(e.get("rel_path") or "") for e in file_entries]
        val_cap = cls.compute_validator_file_cap(rels)
        new_code = 0
        file_mode_code = 0
        monoliths = 0
        for e in file_entries:
            rel = str(e.get("rel_path") or "").lower()
            is_code = rel.endswith(cls.CODE_EXTS)
            is_test = "/tests/" in f"/{rel}"
            if is_code and not bool(e.get("exists")) and not is_test:
                new_code += 1
            elif is_code and not is_test and e.get("mode") == "FILE":
                file_mode_code += 1
            if e.get("oo_tier") == "legacy_monolith" or int(e.get("lines") or 0) >= 750:
                monoliths += 1

        is_complex = new_code > 0 or file_mode_code > 0 or (
            monoliths >= 2 and len(file_entries) > 4
        )
        entropy_tier = "complex_file" if is_complex else "mechanical_patch"
        stepped_down = drops >= cls.STREAM_DROP_SPLIT_THRESHOLD

        if stepped_down:
            min_kb, max_kb = cls.STREAM_DROP_MIN_KB, cls.STREAM_DROP_MAX_KB
            min_files, max_files = 2, min(3, val_cap)
            cap_band = "step_down_error_stream"
        elif entropy_tier == "mechanical_patch":
            min_kb, max_kb = (16, 24) if norm_gear == "HIGH" else (18, 28)
            min_files = 4 if norm_gear == "HIGH" else 5
            max_files = min(6 if norm_gear == "HIGH" else val_cap, val_cap)
            cap_band = "80-90%"
        else:
            min_kb, max_kb = (18, 24) if norm_gear == "HIGH" else (20, 30)
            min_files, max_files = 2, min(4, val_cap)
            cap_band = "80-90%"

        est_bytes = sum(cls.estimate_entry_output_bytes(e) for e in file_entries)
        return {
            "entropy_tier": entropy_tier,
            "gear": norm_gear,
            "turn_capacity_target": cap_band,
            "stepped_down": stepped_down,
            "consecutive_stream_drops": drops,
            "validator_file_cap": val_cap,
            "recommended_min_files": min_files,
            "recommended_max_files": max_files,
            "target_min_kb": min_kb,
            "target_max_kb": max_kb,
            "target_max_bytes": max_kb * 1024,
            "estimated_output_bytes": est_bytes,
            "new_code_files": new_code,
            "file_mode_code_files": file_mode_code,
        }

    @classmethod
    def _format_leaf_batch_id(cls, base_id: str, index_zero: int) -> str:
        """Format deterministic <=24-char leaf batch ID from base_id and index."""
        clean = str(base_id or "B1").strip() or "B1"
        suffix = chr(ord("A") + (index_zero % 26))
        if index_zero >= 26:
            suffix = f"{suffix}{index_zero // 26}"
        max_stem = max(1, cls.MAX_BATCH_ID_CHARS - len(suffix))
        return f"{clean[:max_stem]}{suffix}"

    @classmethod
    def partition_k_leaf_batches(
        cls,
        file_entries: Sequence[Mapping[str, Any]],
        batch_id: str = "B1",
        gear: str = "MED",
        consecutive_stream_drops: int = 0,
    ) -> Dict[str, Any]:
        """Partition active batch entries into K right-sized leaf batches in 1 shot."""
        profile = cls.calibrate_batch(
            file_entries, gear=gear, consecutive_stream_drops=consecutive_stream_drops
        )
        if not file_entries:
            return {
                "needs_split": False, "leaf_count": 0, "leaves": [],
                "entropy_tier": profile["entropy_tier"],
                "target_max_bytes": profile["target_max_bytes"],
                "estimated_output_bytes": 0, "advisory": None,
            }
        units = cls.pair_lib_and_test_units(file_entries)
        max_files = int(profile["recommended_max_files"])
        max_bytes = int(profile["target_max_bytes"])
        raw_leaves: List[List[Dict[str, Any]]] = []
        cur_leaf: List[Dict[str, Any]] = []
        cur_bytes = 0

        for unit in units:
            u_bytes = sum(cls.estimate_entry_output_bytes(e) for e in unit)
            cand_rels = [str(e.get("rel_path") or "") for e in [*cur_leaf, *unit]]
            cand_cap = min(max_files, cls.compute_validator_file_cap(cand_rels))
            if cur_leaf and (
                len(cand_rels) > cand_cap or (cur_bytes + u_bytes) > max_bytes
            ):
                raw_leaves.append(cur_leaf)
                cur_leaf = list(unit)
                cur_bytes = u_bytes
            else:
                cur_leaf.extend(unit)
                cur_bytes += u_bytes
        if cur_leaf:
            raw_leaves.append(cur_leaf)

        leaves: List[Dict[str, Any]] = []
        for idx, grp in enumerate(raw_leaves):
            l_rels = [str(e.get("rel_path") or "") for e in grp]
            l_bytes = sum(cls.estimate_entry_output_bytes(e) for e in grp)
            l_lines = sum(max(0, int(e.get("lines") or 0)) for e in grp)
            leaves.append({
                "id": cls._format_leaf_batch_id(batch_id, idx),
                "expected_files": l_rels,
                "estimated_output_bytes": l_bytes,
                "verified_total_lines": l_lines,
            })

        needs_split = len(leaves) >= 2
        advisory: Optional[str] = None
        if needs_split:
            leaf_desc = ", ".join(
                f"{lf['id']} ({len(lf['expected_files'])}f, "
                f"~{round(lf['estimated_output_bytes'] / 1024, 1)} KB)"
                for lf in leaves
            )
            advisory = (
                f"{cls.K_LEAF_SPLIT_ADVISORY_CODE}: batch {batch_id or 'current'} "
                f"({len(file_entries)} files, ~{round(profile['estimated_output_bytes'] / 1024, 1)} KB "
                f"{profile['entropy_tier']}) exceeds single-turn target "
                f"(<= {max_files} files / <= {profile['target_max_kb']} KB); "
                f"partition into {len(leaves)} leaf batches in ONE split_current shot: "
                f"{leaf_desc}."
            )
        return {
            "needs_split": needs_split,
            "leaf_count": len(leaves),
            "leaves": leaves,
            "entropy_tier": profile["entropy_tier"],
            "target_max_bytes": max_bytes,
            "estimated_output_bytes": profile["estimated_output_bytes"],
            "advisory": advisory,
        }

    @classmethod
    def inspect_paths_for_split(
        cls, paths: WorkspacePaths, rel_paths: Sequence[str]
    ) -> List[Dict[str, Any]]:
        """Inspect verified disk line counts and PATCH/FILE modes for rel_paths."""
        entries: List[Dict[str, Any]] = []
        for raw_rel in rel_paths:
            clean = str(raw_rel or "").strip().lstrip("./")
            if not clean:
                continue
            target_p, err = paths.resolve_safe_file_target(clean)
            if err is not None or target_p is None or not target_p.is_file():
                entries.append({
                    "rel_path": clean, "exists": False, "bytes": 0, "lines": 0,
                    "mode": "FILE", "mandatory_patch": False, "oo_tier": "deep_module",
                })
                continue
            norm_rel = paths.format_rel(target_p)
            st = target_p.stat()
            txt = target_p.read_text(encoding="utf-8", errors="replace")
            ln_cnt = PackHeadroomGuard.count_text_lines(txt)
            is_patch = int(st.st_size) >= cls.PATCH_THRESHOLD_BYTES
            entries.append({
                "rel_path": norm_rel, "exists": True,
                "bytes": int(st.st_size), "lines": ln_cnt,
                "mode": "PATCH" if is_patch else "FILE",
                "mandatory_patch": is_patch,
                "oo_tier": "legacy_monolith" if ln_cnt >= 750 else "deep_module",
            })
        return entries

    @classmethod
    def evaluate_split_current(
        cls,
        paths: WorkspacePaths,
        current_files: Sequence[str],
        insert_batches: Sequence[Mapping[str, Any]],
        gear: str = "MED",
        current_id: str = "B1",
    ) -> Tuple[bool, Dict[str, Any]]:
        """Verify split_current partitions all remaining work into right-sized K leaves."""
        if len(insert_batches) != 1:
            return True, {
                "k_leaf_count": 1 + len(insert_batches),
                "degenerate_two_way": False,
                "error": None,
            }
        tail = insert_batches[0]
        tail_id = str(tail.get("id") or f"{current_id}B")
        tail_gear = str(tail.get("gear") or gear or "MED")
        tail_rels = [str(p) for p in (tail.get("expected_files") or [])]
        tail_entries = cls.inspect_paths_for_split(paths, tail_rels)
        tail_plan = cls.partition_k_leaf_batches(
            tail_entries, batch_id=tail_id, gear=tail_gear
        )
        val_cap = cls.compute_validator_file_cap(tail_rels)
        over_val_cap = len(tail_rels) > val_cap
        is_complex_tail = tail_plan["entropy_tier"] == "complex_file"
        over_entropy_tail = tail_plan["needs_split"] and (
            (is_complex_tail and len(tail_rels) > 4)
            or tail_plan["estimated_output_bytes"] > int(tail_plan["target_max_bytes"] * 1.15)
        )
        if not over_val_cap and not over_entropy_tail:
            return True, {
                "k_leaf_count": 2,
                "degenerate_two_way": False,
                "tail_verified_lines": sum(int(e["lines"]) for e in tail_entries),
                "error": None,
            }
        all_entries = [
            *cls.inspect_paths_for_split(paths, current_files),
            *tail_entries,
        ]
        full_plan = cls.partition_k_leaf_batches(
            all_entries, batch_id=current_id, gear=tail_gear
        )
        leaf_hint = ", ".join(
            f"{lf['id']} ({len(lf['expected_files'])} files)"
            for lf in full_plan["leaves"]
        )
        err = (
            f"[SPRINT_UPDATE] split_current degenerate 2-way split leaves "
            f"oversized tail batch {tail_id!r} ({len(tail_rels)} files, "
            f"{sum(int(e['lines']) for e in tail_entries)} verified disk lines, "
            f"~{round(tail_plan['estimated_output_bytes'] / 1024, 1)} KB "
            f"{tail_plan['entropy_tier']}). Fix: partition all remaining files "
            f"into K={max(3, full_plan['leaf_count'])} right-sized leaf batches "
            f"in ONE split_current shot ({leaf_hint})."
        )
        return False, {
            "k_leaf_count": full_plan["leaf_count"],
            "degenerate_two_way": True,
            "recommended_leaves": full_plan["leaves"],
            "error": err,
        }

    @classmethod
    def _render_stream_drop_template(
        cls, drops: int, batch_id: str, projects_root: Optional[Path] = None
    ) -> str:
        """Load and hydrate Stream-Drop Step-Down Advisory via PromptLoader."""
        raw = ""
        if projects_root is not None:
            raw = workspace.PromptLoader(
                projects_root=Path(projects_root)
            ).readPromptTemplate("sprint_prebatch_contract")
        if not raw:
            raw = workspace.PromptLoader().readPromptTemplate(
                "sprint_prebatch_contract"
            )
        match = re.search(
            r"^##[ \t]+Stream-Drop Step-Down Advisory[ \t]*\n([\s\S]*?)(?=^##[ \t]+|\Z)",
            raw,
            re.MULTILINE,
        )
        sec = (match.group(1) if match else raw).strip()
        hydrated = workspace.PromptLoader.hydrateTemplate(
            sec,
            variables={
                "CONSECUTIVE_DROPS": drops,
                "BATCH_ID": batch_id or "current",
            },
        )
        clean = " ".join(
            ln.strip() for ln in hydrated.splitlines() if ln.strip()
        )
        if clean.startswith("- "):
            clean = clean[2:].strip()
        return clean.replace("`", "")

    @classmethod
    def build_stream_drop_advisory(
        cls,
        consecutive_drops: Any,
        chat_scope: Optional[str] = None,
        batch_id: str = "",
        projects_root: Optional[Path] = None,
    ) -> Optional[Dict[str, Any]]:
        """Build 12-15 KB step-down advisory when consecutive drops >= 2."""
        try:
            drops = (
                0
                if isinstance(consecutive_drops, bool)
                else max(0, int(consecutive_drops or 0))
            )
        except (TypeError, ValueError):
            drops = 0
        if drops < cls.STREAM_DROP_SPLIT_THRESHOLD:
            return None
        scope = str(chat_scope or "").replace("`", "").strip()
        bid = str(batch_id or "").replace("`", "").strip()
        where = (f" on {scope}" if scope else "") + (
            f" for batch {bid}" if bid else ""
        )
        body = cls._render_stream_drop_template(
            drops, bid, projects_root=projects_root
        )
        head = (
            f"{cls.STREAM_DROP_ADVISORY_CODE}: {drops} consecutive "
            f"ERROR_STREAM cutoffs{where} (<= {cls.STREAM_DROP_MAX_KB} KB)"
        )
        msg = f"{head} - {body}" if body else head
        return {
            "code": cls.STREAM_DROP_ADVISORY_CODE,
            "consecutive_stream_drops": drops,
            "min_output_kb": cls.STREAM_DROP_MIN_KB,
            "max_output_kb": cls.STREAM_DROP_MAX_KB,
            "max_output_bytes": cls.STREAM_DROP_MAX_KB * 1024,
            "chat_scope": scope or None,
            "recommended_op": "split_current",
            "message": msg,
        }
