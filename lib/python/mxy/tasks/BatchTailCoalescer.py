"""Coalesces trivial < 8 KB tail changelog and version micro-batches."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .WorkspacePaths import WorkspacePaths


class BatchTailCoalescer:
    """Folds trivial < 8 KB version/changelog tail batches into prior batches."""

    MAX_TAIL_BYTES: int = 8 * 1024
    MAX_FILES_DEFAULT: int = 6
    MAX_FILES_WITH_CONFIG: int = 8
    CONFIG_DOC_BONUS_MIN: int = 3
    MAX_PROMPT_CHARS: int = 800
    CONFIG_DOC_EXTS: Tuple[str, ...] = (".json", ".md", ".markdown")
    CODE_EXTS: Tuple[str, ...] = (".py", ".js", ".mjs", ".cjs")
    TRIVIAL_BASENAMES = frozenset({
        "changelog.md",
        "changelog.markdown",
        "project.json",
        "manifest.json",
        "package.json",
        "pyproject.toml",
        "version",
        "version.txt",
        "version.json",
        "version.py",
        "gemx_defaults.json",
    })
    _VERSION_META_RE = re.compile(
        r"^(?:.*[_-])?version(?:[_-].*)?\.(?:json|txt|md|toml|cfg|ini|py)$",
        re.IGNORECASE,
    )

    @classmethod
    def isTrivialMetadataFile(cls, rel_path: str) -> bool:
        """Return True when rel_path is a changelog, manifest, project, or version file."""
        clean = str(rel_path or "").strip().replace("\\", "/")
        if not clean:
            return False
        leaf = clean.rsplit("/", 1)[-1].lower()
        if leaf in cls.TRIVIAL_BASENAMES:
            return True
        return bool(cls._VERSION_META_RE.match(leaf))

    @classmethod
    def _isTrivialBatch(cls, batch: Mapping[str, Any]) -> bool:
        """Return True when batch has >= 1 expected_file and all are trivial metadata."""
        files = [
            str(p or "").strip()
            for p in (batch.get("expected_files") or ())
            if str(p or "").strip()
        ]
        return bool(files) and all(cls.isTrivialMetadataFile(rel) for rel in files)

    @classmethod
    def isSubstantiveBatch(cls, batch: Mapping[str, Any]) -> bool:
        """Return True when batch modifies at least one code or test file."""
        files = [str(p or "").strip() for p in (batch.get("expected_files") or ())]
        for rel in files:
            if not rel or cls.isTrivialMetadataFile(rel):
                continue
            if rel.lower().endswith(cls.CODE_EXTS):
                return True
        return False

    @classmethod
    def computeFileCap(cls, rel_paths: Sequence[str]) -> int:
        """Return 6-file default or 8-file config/doc-weighted batch ceiling."""
        cfg_cnt = sum(
            1
            for p in rel_paths
            if str(p or "").strip().lower().endswith(cls.CONFIG_DOC_EXTS)
        )
        if cfg_cnt >= cls.CONFIG_DOC_BONUS_MIN:
            return cls.MAX_FILES_WITH_CONFIG
        return cls.MAX_FILES_DEFAULT

    @classmethod
    def estimateFileOutputBytes(
        cls, rel_path: str, paths: Optional[WorkspacePaths] = None
    ) -> int:
        """Estimate Mode B visible output bytes for one tail metadata file."""
        clean = str(rel_path or "").strip().lstrip("./")
        low = clean.lower()
        disk_sz = 0
        if paths is not None and clean:
            target_p, err = paths.resolve_safe_file_target(clean)
            if err is None and target_p is not None and target_p.is_file():
                try:
                    disk_sz = int(target_p.stat().st_size)
                except OSError:
                    disk_sz = 0
        if cls.isTrivialMetadataFile(clean):
            if low.endswith((".md", ".markdown")):
                return min(2_400, max(1_000, disk_sz // 6)) if disk_sz else 1_800
            return min(1_800, max(600, disk_sz)) if disk_sz else 1_200
        return max(3_600, min(9_500, disk_sz)) if disk_sz else 5_200

    @classmethod
    def estimateBatchOutputBytes(
        cls,
        batch: Mapping[str, Any],
        paths: Optional[WorkspacePaths] = None,
    ) -> int:
        """Estimate total visible Mode B output bytes for batch."""
        explicit = batch.get("estimated_output_bytes")
        if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit > 0:
            return explicit
        files = [str(p or "").strip() for p in (batch.get("expected_files") or ())]
        return sum(cls.estimateFileOutputBytes(rel, paths=paths) for rel in files if rel)

    @classmethod
    def canCoalesceTail(
        cls,
        prev_batch: Mapping[str, Any],
        tail_batch: Mapping[str, Any],
        paths: Optional[WorkspacePaths] = None,
        max_tail_bytes: int = MAX_TAIL_BYTES,
    ) -> Tuple[bool, str]:
        """Evaluate whether tail_batch can fold safely into prev_batch."""
        tail_files = [
            str(p or "").strip()
            for p in (tail_batch.get("expected_files") or ())
            if str(p or "").strip()
        ]
        if not tail_files:
            return False, "empty_tail"
        if not all(cls.isTrivialMetadataFile(rel) for rel in tail_files):
            return False, "non_trivial_tail"
        if not cls.isSubstantiveBatch(prev_batch):
            return False, "prev_not_substantive"
        prev_hook = str(prev_batch.get("post_batch_hook") or "").strip()
        tail_hook = str(tail_batch.get("post_batch_hook") or "").strip()
        if tail_hook and prev_hook and tail_hook != prev_hook:
            return False, "hook_mismatch"
        est_bytes = cls.estimateBatchOutputBytes(tail_batch, paths=paths)
        if est_bytes >= max(1, int(max_tail_bytes)):
            return False, "tail_over_byte_limit"
        prev_files = [
            str(p or "").strip()
            for p in (prev_batch.get("expected_files") or ())
            if str(p or "").strip()
        ]
        merged = list(dict.fromkeys([*prev_files, *tail_files]))
        if len(merged) > cls.computeFileCap(merged):
            return False, "file_cap_exceeded"
        return True, "ok"

    @classmethod
    def mergeBatches(
        cls, prev_batch: Mapping[str, Any], tail_batch: Mapping[str, Any]
    ) -> Dict[str, Any]:
        """Merge trivial tail_batch expected_files and prompt into prev_batch."""
        merged = dict(prev_batch)
        prev_files = [
            str(p or "").strip()
            for p in (prev_batch.get("expected_files") or ())
            if str(p or "").strip()
        ]
        tail_files = [
            str(p or "").strip()
            for p in (tail_batch.get("expected_files") or ())
            if str(p or "").strip()
        ]
        merged["expected_files"] = list(dict.fromkeys([*prev_files, *tail_files]))
        prev_prompt = str(prev_batch.get("prompt") or "").strip()
        tail_prompt = str(tail_batch.get("prompt") or "").strip()
        if tail_prompt and tail_prompt not in prev_prompt:
            joined = f"{prev_prompt}\n{tail_prompt}" if prev_prompt else tail_prompt
            merged["prompt"] = joined[: cls.MAX_PROMPT_CHARS]
        if isinstance(prev_batch.get("input_files"), list) or isinstance(
            tail_batch.get("input_files"), list
        ):
            combined_in = [
                *(prev_batch.get("input_files") or ()),
                *(tail_batch.get("input_files") or ()),
            ]
            merged["input_files"] = [
                dict(x) if isinstance(x, Mapping) else x for x in combined_in
            ]
        return merged

    @classmethod
    def coalesceTailBatches(
        cls,
        batches: Sequence[Mapping[str, Any]],
        paths: Optional[WorkspacePaths] = None,
        max_tail_bytes: int = MAX_TAIL_BYTES,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """Fold trailing < 8 KB version/changelog micro-batches into prior batches."""
        out: List[Dict[str, Any]] = [dict(b) for b in batches]
        if len(out) < 2:
            return out, False
        anchor_idx = len(out) - 1
        while anchor_idx >= 0 and cls._isTrivialBatch(out[anchor_idx]):
            anchor_idx -= 1
        if anchor_idx < 0 or anchor_idx == len(out) - 1:
            return out, False
        if not cls.isSubstantiveBatch(out[anchor_idx]):
            return out, False

        target = dict(out[anchor_idx])
        tail_run = out[anchor_idx + 1 :]
        budget_limit = max(1, int(max_tail_bytes))
        used_tail_bytes = 0
        folded_count = 0
        for tail_batch in tail_run:
            rem_budget = budget_limit - used_tail_bytes
            ok, _reason = cls.canCoalesceTail(
                target, tail_batch, paths=paths, max_tail_bytes=rem_budget
            )
            if not ok:
                break
            used_tail_bytes += cls.estimateBatchOutputBytes(tail_batch, paths=paths)
            target = cls.mergeBatches(target, tail_batch)
            folded_count += 1
        if folded_count == 0:
            return out, False
        rebuilt = [*out[:anchor_idx], target, *tail_run[folded_count:]]
        return rebuilt, True
