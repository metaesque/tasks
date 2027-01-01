"""Transactional lossless splitter from WORK_BACKLOG.md into work cards."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter, BaseWorkspacePaths

from .WorkCardCodec import WorkCardCodec


class WorkBacklogSplitter:
    """Splits WORK_BACKLOG.md Sprint and Work Item sections into active cards."""

    BACKLOG_FILENAME: str = "WORK_BACKLOG.md"
    WORK_DIR_NAME: str = "work"
    STAGING_DIR_NAME: str = ".staging"
    STAGE_MANIFEST_NAME: str = "stage_manifest.json"
    STATE_FILENAME: str = ".split_state.json"

    _SECTION_HEADING_RE = re.compile(
        r"^###\s+(?:\*\*)?(Sprint|Work Item)\s+"
        r"([A-Za-z0-9][A-Za-z0-9_.-]{0,63})(?:\*\*)?"
        r"(?:\s*[:\-]\s*(.*))?$",
        re.IGNORECASE,
    )
    _FENCE_RE = re.compile(r"^\s*([`~]{3,})")
    _BOUNDARY_HEADING_RE = re.compile(r"^#{1,3}\s+")
    _META_BULLET_RE = re.compile(
        r"^\s*(?:[-*]\s+)?(?:\*\*)?"
        r"(Status|Priority|Modality|Target Projects|Projects|After|"
        r"Depends On|Blocked By)(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+?)\s*$",
        re.IGNORECASE,
    )

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        source_path: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind zero-CWD workspace root, optional source backlog, and work dir."""
        self.base_paths = workspace.BaseWorkspacePaths(
            anchor_file=Path(__file__),
            projects_root=projects_root,
            project_name="tasks",
            environ=environ,
        )
        self.projects_root = self.base_paths.projects_root
        self._explicit_source = (
            Path(source_path).expanduser().resolve() if source_path else None
        )
        self._explicit_work_dir = (
            Path(work_dir).expanduser().resolve() if work_dir else None
        )

    def resolveSourcePath(
        self, source_path: Optional[Path | str] = None
    ) -> Path:
        """Resolve config/local/WORK_BACKLOG.md falling back to config/."""
        if source_path is not None:
            return Path(source_path).expanduser().resolve()
        if self._explicit_source is not None:
            return self._explicit_source
        local_cand = self.base_paths.localConfigDir(self.BACKLOG_FILENAME)
        if local_cand.is_file():
            return local_cand
        fallback = (
            self.projects_root / "config" / self.BACKLOG_FILENAME
        ).resolve()
        if fallback.is_file():
            return fallback
        return local_cand

    def resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path:
        """Resolve target work directory defaulting to config/local/work."""
        if work_dir is not None:
            return Path(work_dir).expanduser().resolve()
        if self._explicit_work_dir is not None:
            return self._explicit_work_dir
        return self.base_paths.localConfigDir(self.WORK_DIR_NAME)

    @classmethod
    def _updateFenceState(
        cls, line: str, active_fence: Optional[Tuple[str, int]]
    ) -> Optional[Tuple[str, int]]:
        """Track fenced code block open/close state across Markdown lines."""
        match = cls._FENCE_RE.match(line)
        if not match:
            return active_fence
        marker = match.group(1)
        ch, length = marker[0], len(marker)
        if active_fence is None:
            return (ch, length)
        if active_fence[0] == ch and length >= active_fence[1]:
            return None
        return active_fence

    @classmethod
    def _extractMetadata(
        cls,
        work_id: str,
        raw_kind: str,
        raw_title: str,
        body_lines: Sequence[str],
    ) -> Dict[str, Any]:
        """Extract frontmatter fields from heading and top-level metadata lines."""
        modality = (
            "work_item" if raw_kind.strip().lower() == "work item" else "sprint"
        )
        clean_title = raw_title.strip().strip("*").strip() or work_id
        fields: Dict[str, Any] = {
            "id": work_id,
            "title": clean_title,
            "status": WorkCardCodec.DEFAULT_STATUS,
            "priority": WorkCardCodec.DEFAULT_PRIORITY,
            "modality": modality,
            "target_projects": [],
            "after": [],
        }
        fence: Optional[Tuple[str, int]] = None
        for line in body_lines[1:]:
            fence = cls._updateFenceState(line, fence)
            if fence is not None:
                continue
            m = cls._META_BULLET_RE.match(line)
            if not m:
                continue
            key = m.group(1).strip().lower()
            val = m.group(2).strip().rstrip(".")
            if key == "status":
                fields["status"] = val.split()[0].lower() if val else "ready"
            elif key == "priority":
                fields["priority"] = val.split()[0] if val else "P2"
            elif key == "modality":
                fields["modality"] = val.lower().replace(" ", "_")
            elif key in ("target projects", "projects"):
                fields["target_projects"] = cls._parseProseProjects(val)
            elif key in ("after", "depends on", "blocked by"):
                fields["after"] = cls._parseProseDeps(val)
        return WorkCardCodec.normalizeMeta(fields)

    @classmethod
    def _stripProseAnnotations(cls, raw_val: str) -> str:
        """Remove parenthetical or bracketed prose notes and backticks."""
        cleaned = str(raw_val or "").replace("`", "")
        cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
        cleaned = re.sub(r"\([^)]*$", " ", cleaned)
        cleaned = re.sub(r"\[[^\]]*\]", " ", cleaned)
        return cleaned

    @classmethod
    def _parseProseProjects(cls, raw_val: str) -> List[str]:
        """Extract normalized project slugs from a prose Target Projects line."""
        stop_words = frozenset(
            {
                "and",
                "or",
                "plus",
                "with",
                "only",
                "via",
                "none",
                "n/a",
                "tbd",
                "all",
                "general",
                "workspace",
                "root",
                "config",
                "optional",
                "primary",
                "secondary",
                "lockstep",
            }
        )
        cleaned = cls._stripProseAnnotations(raw_val)
        out: List[str] = []
        seen = set()
        for raw_tok in re.split(r"[,;+&\s]+", cleaned):
            tok = raw_tok.strip("*:.'\"()[]{}").lower()
            if not tok or tok in stop_words or "/" in tok or "." in tok:
                continue
            try:
                slug = WorkCardCodec.normalizeProject(tok)
            except ValueError:
                continue
            if slug and slug not in seen:
                seen.add(slug)
                out.append(slug)
        return out

    @classmethod
    def _parseProseDeps(cls, raw_val: str) -> List[str]:
        """Extract normalized prerequisite work IDs from a prose After line."""
        stop_words = frozenset(
            {
                "none",
                "n/a",
                "-",
                "and",
                "or",
                "after",
                "with",
                "optional",
                "tbd",
                "pending",
                "done",
                "completed",
            }
        )
        cleaned = cls._stripProseAnnotations(raw_val)
        out: List[str] = []
        seen = set()
        for raw_tok in re.split(r"[,;+\s]+", cleaned):
            tok = raw_tok.strip("*:.'\"()[]{}")
            if not tok or tok.lower() in stop_words:
                continue
            try:
                work_id = WorkCardCodec.normalizeId(tok)
            except ValueError:
                continue
            if work_id not in seen:
                seen.add(work_id)
                out.append(work_id)
        return out

    @classmethod
    def parseBacklog(cls, raw_text: str) -> List[Dict[str, Any]]:
        """Parse Sprint and Work Item sections preserving 100% of body prose."""
        norm = WorkCardCodec.normalizeLf(raw_text)
        lines = norm.split("\n")
        if lines and lines[-1] == "":
            lines = lines[:-1]
        starts: List[Tuple[int, str, str, str]] = []
        boundaries: List[int] = []
        fence: Optional[Tuple[str, int]] = None
        for idx, line in enumerate(lines):
            fence = cls._updateFenceState(line, fence)
            if fence is not None:
                continue
            sec_m = cls._SECTION_HEADING_RE.match(line)
            if sec_m:
                starts.append(
                    (idx, sec_m.group(1), sec_m.group(2), sec_m.group(3) or "")
                )
                boundaries.append(idx)
            elif cls._BOUNDARY_HEADING_RE.match(line):
                boundaries.append(idx)

        cards: List[Dict[str, Any]] = []
        seen_ids = set()
        for start_idx, raw_kind, raw_id, raw_title in starts:
            work_id = WorkCardCodec.normalizeId(raw_id)
            if work_id in seen_ids:
                raise ValueError(f"Duplicate backlog section id: {work_id}")
            seen_ids.add(work_id)
            end_idx = len(lines)
            for b_idx in boundaries:
                if b_idx > start_idx:
                    end_idx = b_idx
                    break
            sec_lines = lines[start_idx:end_idx]
            body = "\n".join(sec_lines) + "\n"
            meta = cls._extractMetadata(work_id, raw_kind, raw_title, sec_lines)
            rel_path = WorkCardCodec.resolveBucketRelPath(
                meta["id"], meta["target_projects"]
            )
            cards.append(
                {
                    "id": meta["id"],
                    "meta": meta,
                    "body": body,
                    "rel_path": rel_path,
                    "start_line": start_idx + 1,
                    "end_line": end_idx,
                }
            )
        return cards

    def loadSplitState(self, work_dir: Path) -> Dict[str, Any]:
        """Load persisted split receipt state from .split_state.json."""
        state_path = work_dir / self.STATE_FILENAME
        if not state_path.is_file():
            return {"schema_version": 1, "cards": {}}
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema_version": 1, "cards": {}}
        if not isinstance(raw, dict):
            return {"schema_version": 1, "cards": {}}
        cards = raw.get("cards")
        return {
            "schema_version": 1,
            "cards": cards if isinstance(cards, dict) else {},
        }

    @classmethod
    def _inspectExistingCard(
        cls,
        target_path: Path,
        rendered: str,
        source_mtime: float,
        prior_rec: Optional[Mapping[str, Any]],
        force: bool,
    ) -> Tuple[str, str]:
        """Classify existing active card as unchanged, update, or skip."""
        disk_text = WorkCardCodec.normalizeLf(
            target_path.read_text(encoding="utf-8")
        )
        if disk_text == rendered:
            return "unchanged", "identical"
        if force:
            return "update", "forced"

        disk_sha = WorkCardCodec.computeSha256(disk_text)
        disk_mtime = target_path.stat().st_mtime
        recorded_sha = (
            str(prior_rec.get("file_sha256") or "")
            if isinstance(prior_rec, Mapping)
            else ""
        )
        hand_edited = False
        if recorded_sha:
            hand_edited = disk_sha != recorded_sha
        else:
            disk_meta, disk_body = WorkCardCodec.parseCard(disk_text)
            embedded_sha = str(disk_meta.get("split_sha256") or "")
            if embedded_sha and disk_meta.get("id"):
                live_hash = WorkCardCodec.computeCardHash(disk_meta, disk_body)
                hand_edited = live_hash != embedded_sha
            else:
                hand_edited = True
        if hand_edited:
            return "skip_hand_edited", "hand_edited"
        if disk_mtime > source_mtime + 1e-6:
            return "skip_hand_edited", "newer_than_source"
        return "update", "source_updated"

    def planSplit(
        self,
        source_path: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Parse backlog and compute transactional create/update/skip plan."""
        src = self.resolveSourcePath(source_path)
        if not src.is_file():
            raise FileNotFoundError(f"Backlog file not found: {src}")
        wdir = self.resolveWorkDir(work_dir)
        raw_text = src.read_text(encoding="utf-8")
        source_mtime = src.stat().st_mtime
        sections = self.parseBacklog(raw_text)
        state = self.loadSplitState(wdir)
        prior_cards = state.get("cards", {})

        items: List[Dict[str, Any]] = []
        counts = {
            "create": 0,
            "update": 0,
            "unchanged": 0,
            "skip_hand_edited": 0,
        }
        for sec in sections:
            rendered = WorkCardCodec.renderCard(
                sec["meta"], sec["body"], include_split_sha=True
            )
            target_path = wdir / sec["rel_path"]
            if not target_path.exists():
                action, reason = "create", "new_card"
            else:
                action, reason = self._inspectExistingCard(
                    target_path,
                    rendered,
                    source_mtime,
                    prior_cards.get(sec["id"]),
                    force=force,
                )
            counts[action] += 1
            items.append(
                {
                    "id": sec["id"],
                    "title": sec["meta"]["title"],
                    "modality": sec["meta"]["modality"],
                    "target_projects": sec["meta"]["target_projects"],
                    "rel_path": sec["rel_path"],
                    "target_path": str(target_path),
                    "action": action,
                    "reason": reason,
                    "file_sha256": WorkCardCodec.computeSha256(rendered),
                    "card_hash": WorkCardCodec.computeCardHash(
                        sec["meta"], sec["body"]
                    ),
                    "rendered": rendered,
                }
            )
        return {
            "source_path": str(src),
            "source_mtime": source_mtime,
            "work_dir": str(wdir),
            "force": bool(force),
            "total": len(items),
            "counts": counts,
            "items": items,
        }

    def split(
        self,
        mode: str = "dry-run",
        force: bool = False,
        source_path: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
    ) -> Dict[str, Any]:
        """Execute backlog split in dry-run, stage, or commit mode."""
        norm_mode = str(mode or "dry-run").strip().lower().replace("_", "-")
        if norm_mode not in ("dry-run", "stage", "commit"):
            raise ValueError(f"Unsupported split mode: {mode!r}")

        plan = self.planSplit(
            source_path=source_path, work_dir=work_dir, force=force
        )
        wdir = Path(plan["work_dir"])
        written: List[str] = []
        skipped: List[str] = []

        if norm_mode == "stage":
            written, skipped = self._applyStage(wdir, plan)
        elif norm_mode == "commit":
            written, skipped = self._applyCommit(wdir, plan)
        else:
            skipped = [
                it["rel_path"]
                for it in plan["items"]
                if it["action"] == "skip_hand_edited"
            ]

        summary_items = [
            {k: v for k, v in it.items() if k != "rendered"}
            for it in plan["items"]
        ]
        return {
            "ok": True,
            "mode": norm_mode,
            "source_path": plan["source_path"],
            "work_dir": plan["work_dir"],
            "force": plan["force"],
            "total": plan["total"],
            "counts": plan["counts"],
            "written": written,
            "skipped": skipped,
            "items": summary_items,
        }

    def _applyStage(
        self, work_dir: Path, plan: Mapping[str, Any]
    ) -> Tuple[List[str], List[str]]:
        """Write candidate cards and stage_manifest.json into .staging/."""
        stage_root = work_dir / self.STAGING_DIR_NAME
        written: List[str] = []
        skipped: List[str] = []
        manifest_items: List[Dict[str, Any]] = []
        for it in plan["items"]:
            if it["action"] in ("create", "update"):
                dest = stage_root / it["rel_path"]
                workspace.AtomicFileWriter.writeTextAtomic(
                    dest, it["rendered"], normalize_newlines=True
                )
                written.append(f"{self.STAGING_DIR_NAME}/{it['rel_path']}")
            elif it["action"] == "skip_hand_edited":
                skipped.append(it["rel_path"])
            manifest_items.append(
                {k: v for k, v in it.items() if k != "rendered"}
            )
        manifest_payload = {
            "schema_version": 1,
            "staged_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "source_path": plan["source_path"],
            "counts": plan["counts"],
            "items": manifest_items,
        }
        workspace.AtomicFileWriter.writeJsonAtomic(
            stage_root / self.STAGE_MANIFEST_NAME, manifest_payload
        )
        return written, skipped

    def _applyCommit(
        self, work_dir: Path, plan: Mapping[str, Any]
    ) -> Tuple[List[str], List[str]]:
        """Atomically write active cards and persist .split_state.json."""
        state = self.loadSplitState(work_dir)
        state_cards: Dict[str, Any] = dict(state.get("cards") or {})
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        written: List[str] = []
        skipped: List[str] = []
        for it in plan["items"]:
            if it["action"] in ("create", "update"):
                dest = work_dir / it["rel_path"]
                workspace.AtomicFileWriter.writeTextAtomic(
                    dest, it["rendered"], normalize_newlines=True
                )
                written.append(it["rel_path"])
                state_cards[it["id"]] = {
                    "rel_path": it["rel_path"],
                    "file_sha256": it["file_sha256"],
                    "card_hash": it["card_hash"],
                    "source_mtime": plan["source_mtime"],
                    "updated_at": now_iso,
                }
            elif it["action"] == "skip_hand_edited":
                skipped.append(it["rel_path"])
            elif it["action"] == "unchanged" and it["id"] not in state_cards:
                state_cards[it["id"]] = {
                    "rel_path": it["rel_path"],
                    "file_sha256": it["file_sha256"],
                    "card_hash": it["card_hash"],
                    "source_mtime": plan["source_mtime"],
                    "updated_at": now_iso,
                }
        workspace.AtomicFileWriter.writeJsonAtomic(
            work_dir / self.STATE_FILENAME,
            {
                "schema_version": 1,
                "source_path": plan["source_path"],
                "updated_at": now_iso,
                "cards": state_cards,
            },
        )
        return written, skipped
