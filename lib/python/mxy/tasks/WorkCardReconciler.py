"""Reconciles active work cards against completed sprints and ledgers."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.core import workspace  # AtomicFileWriter, BaseWorkspacePaths

from .WorkCardCodec import WorkCardCodec


class WorkCardReconciler:
    """Moves completed or superseded active work cards into completed/YYYY-MM/."""

    WORK_DIR_NAME: str = "work"
    COMPLETED_FILENAME: str = "WORK_COMPLETED.md"
    DONE_STATUSES: frozenset = frozenset(
        {"done", "completed", "complete", "closed"}
    )
    SUPERSEDED_STATUSES: frozenset = frozenset(
        {"superseded", "obsolete", "retired", "cancelled", "canceled"}
    )
    LEDGER_TERMINAL_MAP: Dict[str, str] = {
        "COMPLETED": "completed",
        "SUPERSEDED": "superseded",
    }

    _MONTH_RE = re.compile(r"\b(20\d{2}-(?:0[1-9]|1[0-2]))\b")
    _HEADING_ID_RE = re.compile(
        r"^#{1,4}\s+(?:\*\*)?(?:Sprint|Work Item)\s+"
        r"([A-Za-z0-9][A-Za-z0-9_.-]{0,63})(?:\*\*)?"
        r"(?=$|[\s(:*\u2014\u2013])(.*)$",
        re.IGNORECASE,
    )
    _CHECKED_BULLET_RE = re.compile(
        r"^\s*[-*]\s+\[[xX]\]\s+(?:\*\*)?(?:(?:Sprint|Work Item)\s+)?"
        r"([A-Za-z0-9][A-Za-z0-9_.-]{0,63})(?:\*\*)?"
        r"(?=$|[\s(:*\u2014\u2013])(.*)$",
        re.IGNORECASE,
    )
    _FENCE_RE = re.compile(r"^\s*([`~]{3,})")
    _TABLE_HEADER_SKIP: frozenset = frozenset(
        {"id", "sprint", "work", "item", "card", "status", "date", "title"}
    )

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
        sprints_dir: Optional[Path | str] = None,
        completed_doc: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
        clock_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        """Bind zero-CWD workspace paths, optional overrides, and clock seam."""
        self.base_paths = workspace.BaseWorkspacePaths(
            anchor_file=Path(__file__),
            projects_root=projects_root,
            project_name="tasks",
            environ=environ,
        )
        self.projects_root = self.base_paths.projects_root
        self._explicit_work_dir = (
            Path(work_dir).expanduser().resolve() if work_dir else None
        )
        self._explicit_sprints_dir = (
            Path(sprints_dir).expanduser().resolve() if sprints_dir else None
        )
        self._explicit_completed_doc = (
            Path(completed_doc).expanduser().resolve() if completed_doc else None
        )
        self._clock_fn = clock_fn or (lambda: datetime.now(timezone.utc))

    def resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path:
        """Resolve work portfolio root defaulting to config/local/work."""
        if work_dir is not None:
            return Path(work_dir).expanduser().resolve()
        if self._explicit_work_dir is not None:
            return self._explicit_work_dir
        return self.base_paths.localConfigDir(self.WORK_DIR_NAME)

    def resolveSprintsDir(
        self, sprints_dir: Optional[Path | str] = None
    ) -> Path:
        """Resolve SprintStateLedger directory defaulting to tasks/data/sprints."""
        if sprints_dir is not None:
            return Path(sprints_dir).expanduser().resolve()
        if self._explicit_sprints_dir is not None:
            return self._explicit_sprints_dir
        return (self.projects_root / "tasks" / "data" / "sprints").resolve()

    def resolveCompletedDoc(
        self, completed_doc: Optional[Path | str] = None
    ) -> Path:
        """Resolve config/local/WORK_COMPLETED.md falling back to config/."""
        if completed_doc is not None:
            return Path(completed_doc).expanduser().resolve()
        if self._explicit_completed_doc is not None:
            return self._explicit_completed_doc
        local_cand = self.base_paths.localConfigDir(self.COMPLETED_FILENAME)
        if local_cand.is_file():
            return local_cand
        fallback = (
            self.projects_root / "config" / self.COMPLETED_FILENAME
        ).resolve()
        if fallback.is_file():
            return fallback
        return local_cand

    def _defaultMonth(self) -> str:
        """Return current UTC YYYY-MM month string from injected clock."""
        return self._clock_fn().strftime("%Y-%m")

    @classmethod
    def extractMonth(cls, raw_text: Any, fallback_month: str) -> str:
        """Extract leading YYYY-MM month token from raw_text or use fallback."""
        match = cls._MONTH_RE.search(str(raw_text or ""))
        return match.group(1) if match else fallback_month

    @classmethod
    def _recordEvidence(
        cls,
        index: Dict[str, Dict[str, Any]],
        work_id: str,
        status: str,
        month: str,
        source: str,
    ) -> None:
        """Index completion evidence under all canonical METAXY/MXY keys."""
        entry = {
            "matched_id": work_id,
            "status": status,
            "month": month,
            "source": source,
        }
        for key in WorkCardCodec.canonicalIdKeys(work_id):
            if key not in index:
                index[key] = entry

    def collectLedgerEvidence(
        self, sprints_dir: Optional[Path | str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Scan SprintStateLedger JSON files for COMPLETED and SUPERSEDED IDs."""
        sdir = self.resolveSprintsDir(sprints_dir)
        fallback_month = self._defaultMonth()
        evidence: Dict[str, Dict[str, Any]] = {}
        if not sdir.is_dir():
            return evidence
        for json_path in sorted(sdir.glob("*.json")):
            if json_path.name.startswith("."):
                continue
            try:
                raw = json.loads(json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(raw, dict):
                continue
            raw_status = str(raw.get("status") or "").strip().upper()
            mapped_status = self.LEDGER_TERMINAL_MAP.get(raw_status)
            if not mapped_status:
                continue
            sprint_id = str(raw.get("sprint_id") or json_path.stem).strip()
            if not sprint_id:
                continue
            ts_hint = (
                raw.get("completed_at")
                or raw.get("superseded_at")
                or raw.get("updated_at")
                or ""
            )
            month = self.extractMonth(ts_hint, fallback_month)
            self._recordEvidence(
                evidence, sprint_id, mapped_status, month, "sprint_ledger"
            )
        return evidence

    @classmethod
    def _updateFence(
        cls, line: str, active: Optional[Tuple[str, int]]
    ) -> Optional[Tuple[str, int]]:
        """Track Markdown fenced code blocks while parsing WORK_COMPLETED.md."""
        match = cls._FENCE_RE.match(line)
        if not match:
            return active
        marker = match.group(1)
        ch, length = marker[0], len(marker)
        if active is None:
            return (ch, length)
        if active[0] == ch and length >= active[1]:
            return None
        return active

    @classmethod
    def _parseTableRow(
        cls, line: str, section_month: str
    ) -> Optional[Tuple[str, str, str]]:
        """Extract (id, status, month) from a WORK_COMPLETED.md table row."""
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            return None
        cells = [c.strip().strip("*").strip() for c in stripped.strip("|").split("|")]
        if not cells or all(set(c) <= set("-: ") for c in cells):
            return None
        cand = cells[0].strip()
        if not cand or cand.lower() in cls._TABLE_HEADER_SKIP:
            return None
        if not WorkCardCodec._SAFE_ID_RE.match(cand):
            return None
        if not any(ch.isdigit() or ch == "-" for ch in cand):
            return None
        joined = " ".join(cells)
        status = "superseded" if "superseded" in joined.lower() else "completed"
        month = cls.extractMonth(joined, section_month)
        return cand, status, month

    @classmethod
    def parseCompletedDoc(
        cls, raw_text: str, fallback_month: str = ""
    ) -> Dict[str, Dict[str, Any]]:
        """Parse WORK_COMPLETED.md headings, checkboxes, and tables safely."""
        default_month = fallback_month or datetime.now(timezone.utc).strftime(
            "%Y-%m"
        )
        evidence: Dict[str, Dict[str, Any]] = {}
        section_month = default_month
        active_id: Optional[str] = None
        fence: Optional[Tuple[str, int]] = None

        for line in WorkCardCodec.normalizeLf(raw_text).split("\n"):
            fence = cls._updateFence(line, fence)
            if fence is not None:
                continue
            if line.startswith("## ") or line.startswith("# "):
                section_month = cls.extractMonth(line, section_month)
                active_id = None
                continue
            hm = cls._HEADING_ID_RE.match(line)
            if hm:
                work_id = hm.group(1).strip()
                tail = hm.group(2) or ""
                status = (
                    "superseded" if "superseded" in tail.lower() else "completed"
                )
                month = cls.extractMonth(tail, section_month)
                cls._recordEvidence(
                    evidence, work_id, status, month, "work_completed_doc"
                )
                active_id = work_id
                continue
            bm = cls._CHECKED_BULLET_RE.match(line)
            if bm:
                work_id = bm.group(1).strip()
                tail = bm.group(2) or ""
                status = (
                    "superseded" if "superseded" in tail.lower() else "completed"
                )
                month = cls.extractMonth(tail, section_month)
                cls._recordEvidence(
                    evidence, work_id, status, month, "work_completed_doc"
                )
                active_id = None
                continue
            row_hit = cls._parseTableRow(line, section_month)
            if row_hit is not None:
                work_id, status, month = row_hit
                cls._recordEvidence(
                    evidence, work_id, status, month, "work_completed_doc"
                )
                active_id = None
                continue
            if active_id is not None:
                m_found = cls._MONTH_RE.search(line)
                if m_found:
                    for key in WorkCardCodec.canonicalIdKeys(active_id):
                        if key in evidence and evidence[key]["month"] == section_month:
                            evidence[key]["month"] = m_found.group(1)
        return evidence

    def collectEvidence(
        self,
        sprints_dir: Optional[Path | str] = None,
        completed_doc: Optional[Path | str] = None,
        complete_ids: Iterable[str] = (),
    ) -> Tuple[Dict[str, Dict[str, Any]], Path, Path]:
        """Merge explicit --complete IDs, SprintStateLedger, and completed doc."""
        sdir = self.resolveSprintsDir(sprints_dir)
        cdoc = self.resolveCompletedDoc(completed_doc)
        default_month = self._defaultMonth()
        merged: Dict[str, Dict[str, Any]] = {}

        for raw_id in complete_ids or ():
            clean = str(raw_id or "").strip()
            if not clean:
                continue
            work_id = WorkCardCodec.normalizeId(clean)
            self._recordEvidence(
                merged, work_id, "completed", default_month, "explicit_complete"
            )

        for key, entry in self.collectLedgerEvidence(sdir).items():
            if key not in merged:
                merged[key] = entry

        if cdoc.is_file():
            doc_text = cdoc.read_text(encoding="utf-8")
            for key, entry in self.parseCompletedDoc(
                doc_text, fallback_month=default_month
            ).items():
                if key not in merged:
                    merged[key] = entry

        return merged, sdir, cdoc

    def planReconcile(
        self,
        work_dir: Optional[Path | str] = None,
        sprints_dir: Optional[Path | str] = None,
        completed_doc: Optional[Path | str] = None,
        complete_ids: Iterable[str] = (),
    ) -> Dict[str, Any]:
        """Cross-check active cards against completion sources without writing."""
        wdir = self.resolveWorkDir(work_dir)
        evidence, sdir, cdoc = self.collectEvidence(
            sprints_dir=sprints_dir,
            completed_doc=completed_doc,
            complete_ids=complete_ids,
        )
        active_root = wdir / "active"
        default_month = self._defaultMonth()
        moves: List[Dict[str, Any]] = []
        active_scanned = 0
        matched_explicit: Set[str] = set()

        if active_root.is_dir():
            for md_path in sorted(active_root.rglob("*.md")):
                rel_parts = md_path.relative_to(active_root).parts
                if any(part.startswith(".") for part in rel_parts):
                    continue
                active_scanned += 1
                raw_text = md_path.read_text(encoding="utf-8")
                raw_meta, body = WorkCardCodec.parseCard(raw_text)
                src_rel = md_path.relative_to(wdir).as_posix()
                meta = WorkCardCodec.inferMeta(raw_meta, body, rel_path=src_rel)
                hit: Optional[Dict[str, Any]] = None
                for key in WorkCardCodec.canonicalIdKeys(meta["id"]):
                    if key in evidence:
                        hit = evidence[key]
                        break
                if hit is None:
                    st = meta["status"]
                    if st in self.DONE_STATUSES:
                        hit = {
                            "matched_id": meta["id"],
                            "status": "completed",
                            "month": default_month,
                            "source": "card_status",
                        }
                    elif st in self.SUPERSEDED_STATUSES:
                        hit = {
                            "matched_id": meta["id"],
                            "status": "superseded",
                            "month": default_month,
                            "source": "card_status",
                        }
                if hit is None:
                    continue
                if hit["source"] == "explicit_complete":
                    matched_explicit.update(
                        WorkCardCodec.canonicalIdKeys(hit["matched_id"])
                    )
                updated_meta = dict(meta)
                updated_meta["status"] = hit["status"]
                rendered = WorkCardCodec.renderCard(
                    updated_meta, body, include_split_sha=True
                )
                dest_rel = f"completed/{hit['month']}/{meta['id']}.md"
                moves.append(
                    {
                        "id": meta["id"],
                        "title": meta["title"],
                        "target_status": hit["status"],
                        "month": hit["month"],
                        "source": hit["source"],
                        "matched_id": hit["matched_id"],
                        "src_rel": src_rel,
                        "dest_rel": dest_rel,
                        "src_path": str(md_path),
                        "dest_path": str(wdir / dest_rel),
                        "rendered": rendered,
                    }
                )

        unmatched_explicit: List[str] = []
        for raw_id in complete_ids or ():
            clean = str(raw_id or "").strip()
            if not clean:
                continue
            keys = set(WorkCardCodec.canonicalIdKeys(clean))
            if not (keys & matched_explicit):
                unmatched_explicit.append(clean)

        return {
            "work_dir": str(wdir),
            "sprints_dir": str(sdir),
            "completed_doc": str(cdoc),
            "active_scanned": active_scanned,
            "matched_count": len(moves),
            "unmatched_explicit": unmatched_explicit,
            "moves": moves,
        }

    def reconcile(
        self,
        mode: str = "dry-run",
        work_dir: Optional[Path | str] = None,
        sprints_dir: Optional[Path | str] = None,
        completed_doc: Optional[Path | str] = None,
        complete_ids: Iterable[str] = (),
    ) -> Dict[str, Any]:
        """Execute completed-card reconciliation in dry-run or commit mode."""
        norm_mode = str(mode or "dry-run").strip().lower().replace("_", "-")
        if norm_mode not in ("dry-run", "commit"):
            raise ValueError(f"Unsupported reconcile mode: {mode!r}")

        plan = self.planReconcile(
            work_dir=work_dir,
            sprints_dir=sprints_dir,
            completed_doc=completed_doc,
            complete_ids=complete_ids,
        )
        moved: List[str] = []
        if norm_mode == "commit":
            for item in plan["moves"]:
                src_p = Path(item["src_path"])
                dest_p = Path(item["dest_path"])
                workspace.AtomicFileWriter.writeTextAtomic(
                    dest_p, item["rendered"], normalize_newlines=True
                )
                if src_p.exists() and src_p.resolve() != dest_p.resolve():
                    src_p.unlink()
                moved.append(item["dest_rel"])

        summary_moves = [
            {k: v for k, v in it.items() if k != "rendered"}
            for it in plan["moves"]
        ]
        return {
            "ok": True,
            "mode": norm_mode,
            "work_dir": plan["work_dir"],
            "sprints_dir": plan["sprints_dir"],
            "completed_doc": plan["completed_doc"],
            "active_scanned": plan["active_scanned"],
            "matched_count": plan["matched_count"],
            "moved_count": len(moved),
            "moved": moved,
            "unmatched_explicit": plan["unmatched_explicit"],
            "moves": summary_moves,
        }
