"""Domain tickler loader merging curated JSON and Markdown ledgers into events."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .WorkspacePaths import WorkspacePaths


class TicklerLoader:
    """Loads, deduplicates, and normalizes domain ticklers into all-day events."""

    CURATED_JSON_NAME = "curated_ticklers.json"
    FUTURE_MD_NAME = "FUTURE_TICKLERS.md"
    TICKLER_COLOR_ID = "6"
    MAX_SUMMARY_ACTION_CHARS = 96

    ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:\b|\Z)")
    MD_DATED_RE = re.compile(
        r"^\s*[-*]\s+\*\*Due\s+(\d{4}-\d{2}-\d{2})\s+\(([^)]+)\):\*\*\s*(.+?)\s*$"
    )
    MD_TOP_BULLET_RE = re.compile(r"^[-*]\s+")
    MD_GATE_TOPIC_RE = re.compile(
        r"^\s+[-*]\s+\*\*Project Gate and Topic:\*\*\s*(.+?)\s*$"
    )
    MD_CONSEQUENCE_RE = re.compile(
        r"^\s+[-*]\s+\*\*Consequence If Missed:\*\*\s*(.+?)\s*$"
    )
    MD_PROVENANCE_RE = re.compile(
        r"^\s+[-*]\s+\*\*Provenance:\*\*\s*(.+?)\s*$"
    )
    TRAILING_PAREN_RE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")

    def __init__(
        self,
        paths: Optional[WorkspacePaths] = None,
        json_path: Optional[Path] = None,
        md_path: Optional[Path] = None,
    ) -> None:
        """Bind zero-CWD workspace paths and optional tickler ledger overrides."""
        self.paths: WorkspacePaths = paths if paths is not None else WorkspacePaths()
        self.json_path: Path = (
            Path(json_path).expanduser().resolve()
            if json_path is not None
            else self.paths.domain_todo_dir / self.CURATED_JSON_NAME
        )
        self.md_path: Path = (
            Path(md_path).expanduser().resolve()
            if md_path is not None
            else self.paths.domain_todo_dir / self.FUTURE_MD_NAME
        )

    @classmethod
    def parse_iso_date(cls, raw_due: Any) -> Optional[datetime.date]:
        """Parse leading YYYY-MM-DD calendar date or return None if invalid."""
        m = cls.ISO_DATE_RE.match(str(raw_due or "").strip())
        if not m:
            return None
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    @staticmethod
    def _merge_sources(
        existing: Sequence[str], additions: Sequence[str]
    ) -> List[str]:
        """Merge provenance tokens in deterministic order without duplicates."""
        merged: List[str] = []
        seen = set()
        for seq in (existing, additions):
            for raw in seq:
                for tok in str(raw or "").split(";"):
                    clean = tok.strip()
                    if clean and clean not in seen:
                        seen.add(clean)
                        merged.append(clean)
        return merged

    @classmethod
    def _extract_json_sources(
        cls, item: Mapping[str, Any], default_src: str
    ) -> List[str]:
        """Extract deduplicated provenance strings from a curated JSON record."""
        raw_list: List[str] = []
        if isinstance(item.get("sources"), list):
            raw_list.extend(str(s or "") for s in item["sources"])
        if item.get("source"):
            raw_list.append(str(item["source"]))
        merged = cls._merge_sources(raw_list, ())
        return merged if merged else ([default_src] if default_src else [])

    def load_json(self, path: Optional[Path] = None) -> List[Dict[str, Any]]:
        """Parse curated_ticklers.json records into raw normalized dictionaries."""
        target = Path(path).expanduser().resolve() if path is not None else self.json_path
        if not target.is_file():
            return []
        try:
            payload = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []
        raw_items = payload.get("ticklers") if isinstance(payload, Mapping) else payload
        if not isinstance(raw_items, list):
            return []
        default_src = self.paths.format_rel(target)
        out: List[Dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            tid = str(item.get("tickler_id") or "").strip()
            action = str(item.get("action") or "").strip()
            if not tid or not action:
                continue
            out.append(
                {
                    "tickler_id": tid,
                    "due": str(item.get("due") or "").strip(),
                    "topic": str(item.get("topic") or "").strip(),
                    "trigger_gate": str(item.get("trigger_gate") or "").strip(),
                    "action": action,
                    "consequence_if_missed": str(
                        item.get("consequence_if_missed") or ""
                    ).strip(),
                    "sources": self._extract_json_sources(item, default_src),
                    "layer": str(item.get("layer") or "B").strip(),
                }
            )
        return out

    @classmethod
    def _apply_md_subline(cls, current: Dict[str, Any], line: str) -> None:
        """Populate gate, topic, consequence, or provenance from a Markdown line."""
        m_gt = cls.MD_GATE_TOPIC_RE.match(line)
        if m_gt:
            raw_gt = m_gt.group(1).strip()
            m_par = cls.TRAILING_PAREN_RE.match(raw_gt)
            if m_par:
                current["trigger_gate"] = m_par.group(1).strip()
                current["topic"] = m_par.group(2).strip()
            else:
                current["trigger_gate"] = raw_gt
            return
        m_con = cls.MD_CONSEQUENCE_RE.match(line)
        if m_con:
            current["consequence_if_missed"] = m_con.group(1).strip()
            return
        m_prov = cls.MD_PROVENANCE_RE.match(line)
        if m_prov:
            current["sources"] = cls._merge_sources(
                current.get("sources") or (), [m_prov.group(1)]
            )

    def load_markdown(self, path: Optional[Path] = None) -> List[Dict[str, Any]]:
        """Parse dated obligations and provenance from FUTURE_TICKLERS.md."""
        target = Path(path).expanduser().resolve() if path is not None else self.md_path
        if not target.is_file():
            return []
        try:
            lines = target.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            return []
        records: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None
        for line in lines:
            m_due = self.MD_DATED_RE.match(line)
            if m_due:
                current = {
                    "tickler_id": m_due.group(2).strip(),
                    "due": m_due.group(1).strip(),
                    "topic": "",
                    "trigger_gate": "",
                    "action": m_due.group(3).strip(),
                    "consequence_if_missed": "",
                    "sources": [],
                    "layer": "A",
                }
                records.append(current)
                continue
            stripped = line.strip()
            if stripped.startswith("#") or self.MD_TOP_BULLET_RE.match(line):
                current = None
                continue
            if current is not None and stripped:
                self._apply_md_subline(current, line)
        return records

    @classmethod
    def _merge_record(
        cls,
        base: Dict[str, Any],
        incoming: Mapping[str, Any],
        incoming_wins: bool,
    ) -> Dict[str, Any]:
        """Merge two tickler records while preserving provenance union."""
        merged = dict(base)
        for field in ("topic", "trigger_gate", "action", "consequence_if_missed", "layer"):
            inc_val = str(incoming.get(field) or "").strip()
            cur_val = str(merged.get(field) or "").strip()
            if inc_val and (incoming_wins or not cur_val):
                merged[field] = inc_val
        inc_due = str(incoming.get("due") or "").strip()
        cur_due = str(merged.get("due") or "").strip()
        if cls.parse_iso_date(inc_due) is not None:
            if incoming_wins or cls.parse_iso_date(cur_due) is None:
                merged["due"] = inc_due
        elif not cur_due and inc_due:
            merged["due"] = inc_due
        merged["sources"] = cls._merge_sources(
            merged.get("sources") or (), incoming.get("sources") or ()
        )
        return merged

    @classmethod
    def deduplicate(
        cls,
        json_items: Sequence[Mapping[str, Any]],
        md_items: Sequence[Mapping[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Deduplicate ticklers by ID, preferring JSON fields with merged provenance."""
        by_id: Dict[str, Dict[str, Any]] = {}
        for item in json_items:
            tid = str(item.get("tickler_id") or "").strip()
            if not tid:
                continue
            if tid not in by_id:
                by_id[tid] = dict(item)
                by_id[tid]["sources"] = cls._merge_sources(item.get("sources") or (), ())
            else:
                by_id[tid] = cls._merge_record(by_id[tid], item, incoming_wins=False)
        for item in md_items:
            tid = str(item.get("tickler_id") or "").strip()
            if not tid:
                continue
            if tid not in by_id:
                by_id[tid] = dict(item)
                by_id[tid]["sources"] = cls._merge_sources(item.get("sources") or (), ())
            else:
                by_id[tid] = cls._merge_record(by_id[tid], item, incoming_wins=False)
        return sorted(
            by_id.values(),
            key=lambda r: (
                0 if cls.parse_iso_date(r.get("due")) is not None else 1,
                str(r.get("due") or ""),
                str(r.get("trigger_gate") or "").lower(),
                str(r.get("tickler_id") or ""),
            ),
        )

    @classmethod
    def to_event_dict(cls, item: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Normalize a dated tickler record into an all-day calendar event dict."""
        tid = str(item.get("tickler_id") or "").strip()
        due_dt = cls.parse_iso_date(item.get("due"))
        action = str(item.get("action") or "").strip()
        if not tid or due_dt is None or not action:
            return None
        end_dt = due_dt + datetime.timedelta(days=1)
        limit = cls.MAX_SUMMARY_ACTION_CHARS
        short_act = action if len(action) <= limit else action[: limit - 3].rstrip() + "..."
        topic = str(item.get("topic") or "").strip()
        gate = str(item.get("trigger_gate") or "").strip()
        consequence = str(item.get("consequence_if_missed") or "").strip()
        sources = cls._merge_sources(item.get("sources") or (), ())
        provenance = "; ".join(sources)
        layer = str(item.get("layer") or "A").strip()
        desc_lines = [action, ""]
        if gate:
            desc_lines.append(f"Trigger Gate: {gate}")
        if topic:
            desc_lines.append(f"Topic: {topic}")
        if consequence:
            desc_lines.append(f"Consequence If Missed: {consequence}")
        if provenance:
            desc_lines.append(f"Provenance: {provenance}")
        desc_lines.append(f"Layer: {layer}")
        return {
            "tickler_id": tid,
            "kind": "tickler",
            "due": due_dt.isoformat(),
            "start_date": due_dt.isoformat(),
            "end_date": end_dt.isoformat(),
            "start": {"date": due_dt.isoformat()},
            "end": {"date": end_dt.isoformat()},
            "summary": f"[TICKLER] [{tid}] {short_act}",
            "description": "\n".join(desc_lines),
            "topic": topic,
            "trigger_gate": gate,
            "action": action,
            "consequence_if_missed": consequence,
            "sources": sources,
            "provenance": provenance,
            "layer": layer,
            "colorId": cls.TICKLER_COLOR_ID,
        }

    def load(self) -> List[Dict[str, Any]]:
        """Load, deduplicate, and return normalized all-day tickler event dicts."""
        merged = self.deduplicate(self.load_json(), self.load_markdown())
        events: List[Dict[str, Any]] = []
        for rec in merged:
            ev = self.to_event_dict(rec)
            if ev is not None:
                events.append(ev)
        return events
