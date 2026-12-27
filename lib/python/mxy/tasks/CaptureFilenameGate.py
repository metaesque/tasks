"""Mechanical Mode B filename gate rejecting new '_and_' file stems."""

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple


class CaptureFilenameGate:
    """Rejects newly created Mode B FILE paths whose basename stem contains '_and_'."""

    CONJUNCTION_TOKEN = "_and_"

    @classmethod
    def hasConjunctionStem(cls, rel_path_or_name: str | Path) -> bool:
        """Return True when basename stem contains '_and_' case-insensitively."""
        raw = str(rel_path_or_name or "").strip()
        if not raw:
            return False
        leaf = Path(raw).name
        stem = Path(leaf).stem.lower()
        return cls.CONJUNCTION_TOKEN in stem

    @classmethod
    def formatViolationMessage(cls, rel_path: str) -> str:
        """Return self-teaching 422 fix hint for a new '_and_' Mode B FILE path."""
        return (
            f"New [FILE:{rel_path}] basename stem contains '_and_' "
            "(Orwellian single-concept filename rule). Fix: choose a concise "
            "single-concept filename without '_and_' (or split into separate "
            "single-mandate modules); existing on-disk files are exempt."
        )

    @classmethod
    def validateNewFilePath(
        cls,
        rel_path: str,
        target_path: Optional[Path] = None,
    ) -> Optional[str]:
        """Validate one Mode B FILE path, exempting existing on-disk files."""
        if not cls.hasConjunctionStem(rel_path):
            return None
        if target_path is not None and target_path.exists():
            return None
        return cls.formatViolationMessage(rel_path)

    @classmethod
    def _iterCandidateEntries(
        cls, parse_or_blocks: Mapping[str, Any]
    ) -> List[Tuple[str, Optional[Path], str]]:
        """Collect (rel_path, target_path, channel) tuples from parsed Mode B data."""
        has_nested = isinstance(parse_or_blocks.get("blocks"), Mapping)
        blocks: Mapping[str, Any] = (
            parse_or_blocks["blocks"] if has_nested else parse_or_blocks
        )
        candidates: List[Tuple[str, Optional[Path], str]] = []
        for entry in blocks.get("FILE") or ():
            if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                rel_s = str(entry[0] or "").strip()
                tp = entry[1] if isinstance(entry[1], Path) else None
                if rel_s:
                    candidates.append((rel_s, tp, "FILE"))
        for entry in blocks.get("FILE_PART") or ():
            if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                rel_s = str(entry[0] or "").strip()
                tp = entry[1] if isinstance(entry[1], Path) else None
                if rel_s:
                    candidates.append((rel_s, tp, "FILE_PART"))
        if has_nested:
            for qf in parse_or_blocks.get("quarantine_files") or ():
                if not isinstance(qf, Mapping):
                    continue
                rel_s = str(qf.get("rel_path") or "").strip()
                tp = qf.get("target_path")
                if rel_s:
                    candidates.append(
                        (rel_s, tp if isinstance(tp, Path) else None, "FILE")
                    )
        return candidates

    @classmethod
    def collectViolations(
        cls, parse_or_blocks: Mapping[str, Any]
    ) -> List[Dict[str, Any]]:
        """Collect deduplicated 422 filename errors for newly created FILE paths."""
        violations: List[Dict[str, Any]] = []
        seen_rels: Set[str] = set()
        for rel_s, target_p, channel in cls._iterCandidateEntries(parse_or_blocks):
            low = rel_s.lower()
            if low in seen_rels:
                continue
            seen_rels.add(low)
            err_msg = cls.validateNewFilePath(rel_s, target_p)
            if err_msg is not None:
                violations.append(
                    {
                        "channel": channel,
                        "rel_path": rel_s,
                        "line": 1,
                        "open_line": 1,
                        "message": err_msg,
                    }
                )
        return violations

    @classmethod
    def validateParseResult(
        cls, parse_or_blocks: Mapping[str, Any]
    ) -> Optional[str]:
        """Return first 422 filename violation message for parsed blocks, or None."""
        violations = cls.collectViolations(parse_or_blocks)
        if not violations:
            return None
        return str(violations[0]["message"])

    @classmethod
    def reconcileParseResult(cls, parse_res: Dict[str, Any]) -> Dict[str, Any]:
        """Append new-file '_and_' violations onto a CaptureParser result dict."""
        violations = cls.collectViolations(parse_res)
        if not violations:
            return parse_res
        errors = list(parse_res.get("errors") or [])
        existing_msgs = {str(item.get("message") or "") for item in errors}
        for item in violations:
            if item["message"] not in existing_msgs:
                errors.append(item)
                existing_msgs.add(item["message"])
        parse_res["errors"] = errors
        parse_res["ok"] = len(errors) == 0
        if len(errors) == 1:
            parse_res["error_summary"] = str(errors[0]["message"])
        else:
            summary_lines = [f"{len(errors)} validation errors found:"]
            for idx, item in enumerate(errors, 1):
                summary_lines.append(f"  [{idx}] {item['message']}")
            parse_res["error_summary"] = "\n".join(summary_lines)
        return parse_res
