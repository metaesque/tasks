"""Deterministic WORK_INDEX.md compiler and priority-weighted wave solver."""

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.core import workspace  # AtomicFileWriter, BaseWorkspacePaths

from .WorkCardCodec import WorkCardCodec


class WorkIndexCompiler:
    """Scans work cards, compiles WORK_INDEX.md, and solves N-slot waves."""

    WORK_DIR_NAME: str = "work"
    INDEX_FILENAME: str = "WORK_INDEX.md"
    DEFAULT_SLOTS: int = 4
    EXACT_SOLVER_LIMIT: int = 40
    MAX_BRANCH_NODES: int = 50000
    GENERAL_LOCK_SCOPE: str = "workspace-general"
    MV3_VENDOR_CONSUMERS: Tuple[str, ...] = ("audio", "chatx")

    PRIORITY_WEIGHTS: Dict[str, int] = {
        "p0": 100,
        "critical": 100,
        "p1": 70,
        "high": 70,
        "p2": 40,
        "medium": 40,
        "normal": 40,
        "p3": 20,
        "low": 20,
        "p4": 10,
    }
    READY_STATUSES: frozenset = frozenset(
        {"ready", "planned", "open", "queued", "backlog", "todo"}
    )
    DONE_STATUSES: frozenset = frozenset(
        {"done", "completed", "complete", "closed", "superseded"}
    )
    IN_PROGRESS_STATUSES: frozenset = frozenset(
        {"active", "in_progress", "in-progress", "running"}
    )

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind zero-CWD workspace paths and optional work directory override."""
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

    def resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path:
        """Resolve work portfolio root defaulting to config/local/work."""
        if work_dir is not None:
            return Path(work_dir).expanduser().resolve()
        if self._explicit_work_dir is not None:
            return self._explicit_work_dir
        return self.base_paths.localConfigDir(self.WORK_DIR_NAME)

    @classmethod
    def priorityWeight(cls, raw_priority: Any) -> int:
        """Map priority token or positive integer string to numeric weight."""
        if isinstance(raw_priority, int) and not isinstance(raw_priority, bool):
            return max(1, raw_priority)
        token = str(raw_priority or "").strip().lower()
        if token in cls.PRIORITY_WEIGHTS:
            return cls.PRIORITY_WEIGHTS[token]
        if token.isdigit():
            return max(1, int(token))
        return cls.PRIORITY_WEIGHTS["p2"]

    @classmethod
    def expandLockScopes(
        cls, target_projects: Optional[Sequence[str] | str]
    ) -> List[str]:
        """Expand target projects into sorted mutex lock scopes."""
        projects = WorkCardCodec.normalizeProjects(target_projects)
        if not projects:
            return [cls.GENERAL_LOCK_SCOPE]
        scopes: Set[str] = set(projects)
        if "core" in scopes:
            scopes.update(cls.MV3_VENDOR_CONSUMERS)
        return sorted(scopes)

    @classmethod
    def _loadCardFile(
        cls, file_path: Path, work_dir: Path, bucket: str
    ) -> Dict[str, Any]:
        """Parse one Markdown work card file into a normalized descriptor."""
        raw_text = file_path.read_text(encoding="utf-8")
        raw_meta, body = WorkCardCodec.parseCard(raw_text)
        rel_path = file_path.relative_to(work_dir).as_posix()
        meta = WorkCardCodec.inferMeta(raw_meta, body, rel_path=rel_path)
        return {
            "id": meta["id"],
            "title": meta["title"],
            "status": meta["status"],
            "priority": meta["priority"],
            "weight": cls.priorityWeight(meta["priority"]),
            "modality": meta["modality"],
            "target_projects": list(meta["target_projects"]),
            "lock_scopes": cls.expandLockScopes(meta["target_projects"]),
            "after": list(meta["after"]),
            "bucket": bucket,
            "rel_path": rel_path,
            "body_bytes": len(body.encode("utf-8")),
        }

    def scanCards(
        self, work_dir: Optional[Path | str] = None
    ) -> Dict[str, Any]:
        """Scan active/, completed/, and done/ card trees under work_dir."""
        wdir = self.resolveWorkDir(work_dir)
        active_root = wdir / "active"
        active_cards: List[Dict[str, Any]] = []
        completed_ids: Set[str] = set()

        if active_root.is_dir():
            for md_path in sorted(active_root.rglob("*.md")):
                if any(part.startswith(".") for part in md_path.relative_to(active_root).parts):
                    continue
                bucket = md_path.parent.name
                card = self._loadCardFile(md_path, wdir, bucket)
                active_cards.append(card)
                if card["status"] in self.DONE_STATUSES:
                    completed_ids.add(card["id"])

        for done_dir_name in ("completed", "done"):
            done_root = wdir / done_dir_name
            if not done_root.is_dir():
                continue
            for md_path in sorted(done_root.rglob("*.md")):
                if any(part.startswith(".") for part in md_path.relative_to(done_root).parts):
                    continue
                card = self._loadCardFile(md_path, wdir, done_dir_name)
                completed_ids.add(card["id"])

        evaluated = self.evaluateReadiness(active_cards, completed_ids)
        return {
            "work_dir": str(wdir),
            "cards": evaluated,
            "completed_ids": sorted(completed_ids),
            "counts": self._summarizeCounts(evaluated, completed_ids),
        }

    @classmethod
    def evaluateReadiness(
        cls,
        active_cards: Sequence[Mapping[str, Any]],
        completed_ids: Iterable[str] = (),
    ) -> List[Dict[str, Any]]:
        """Annotate active cards with readiness state and missing blockers."""
        done_keys: Set[str] = set()
        for cid in completed_ids:
            done_keys.update(WorkCardCodec.canonicalIdKeys(str(cid or "")))
        for card in active_cards:
            if str(card.get("status") or "").lower() in cls.DONE_STATUSES:
                done_keys.update(
                    WorkCardCodec.canonicalIdKeys(str(card.get("id") or ""))
                )

        annotated: List[Dict[str, Any]] = []
        for raw in active_cards:
            card = dict(raw)
            status = str(card.get("status") or "").lower()
            deps = list(card.get("after") or [])
            missing = [
                dep
                for dep in deps
                if not (set(WorkCardCodec.canonicalIdKeys(dep)) & done_keys)
            ]
            if status in cls.DONE_STATUSES:
                state = "done"
            elif status in cls.IN_PROGRESS_STATUSES:
                state = "in_progress"
            elif status not in cls.READY_STATUSES:
                state = "blocked"
            elif missing:
                state = "blocked"
            else:
                state = "ready"
            card["unsatisfied_after"] = missing
            card["readiness"] = state
            annotated.append(card)

        annotated.sort(
            key=lambda c: (
                0 if c["readiness"] == "ready" else (1 if c["readiness"] == "in_progress" else 2),
                -int(c.get("weight", 0)),
                str(c.get("id", "")),
            )
        )
        return annotated

    @staticmethod
    def _summarizeCounts(
        cards: Sequence[Mapping[str, Any]], completed_ids: Set[str]
    ) -> Dict[str, int]:
        """Count cards by readiness state alongside total completed IDs."""
        counts = {
            "active_total": len(cards),
            "ready": 0,
            "blocked": 0,
            "in_progress": 0,
            "done_in_active": 0,
            "completed_total": len(completed_ids),
        }
        for card in cards:
            state = card.get("readiness")
            if state == "ready":
                counts["ready"] += 1
            elif state == "blocked":
                counts["blocked"] += 1
            elif state == "in_progress":
                counts["in_progress"] += 1
            elif state == "done":
                counts["done_in_active"] += 1
        return counts

    @classmethod
    def _locksConflict(
        cls,
        cand_locks: Set[str] | frozenset,
        used_locks: Set[str] | frozenset,
    ) -> bool:
        """Return True when candidate locks collide with used locks."""
        if not cand_locks or not used_locks:
            return False
        if (
            cls.GENERAL_LOCK_SCOPE in cand_locks
            or cls.GENERAL_LOCK_SCOPE in used_locks
        ):
            return True
        return bool(cand_locks & used_locks)

    @classmethod
    def _greedyFallback(
        cls, ordered: Sequence[Mapping[str, Any]], slots: int
    ) -> List[int]:
        """Select up to slots disjoint cards greedily by descending weight."""
        chosen: List[int] = []
        used: Set[str] = set()
        for idx, card in enumerate(ordered):
            if len(chosen) >= slots:
                break
            locks = set(card.get("lock_scopes") or ())
            if not cls._locksConflict(locks, used):
                chosen.append(idx)
                used.update(locks)
        return chosen

    @classmethod
    def _branchAndBound(
        cls, ordered: Sequence[Mapping[str, Any]], slots: int
    ) -> Tuple[List[int], str]:
        """Find optimal priority-weighted lock-disjoint subset up to slots."""
        count = len(ordered)
        weights = [int(c["weight"]) for c in ordered]
        lock_sets = [frozenset(c["lock_scopes"]) for c in ordered]

        best_key: Tuple[int, int, Tuple[int, ...]] = (0, 0, ())
        best_indices: List[int] = []
        nodes = 0
        budget_hit = False

        def optimisticAdd(start_idx: int, remaining_slots: int) -> int:
            end = min(count, start_idx + remaining_slots)
            return sum(weights[start_idx:end])

        def dfs(
            idx: int,
            used: frozenset,
            cur_weight: int,
            cur_indices: List[int],
        ) -> None:
            nonlocal best_key, best_indices, nodes, budget_hit
            nodes += 1
            if nodes > cls.MAX_BRANCH_NODES:
                budget_hit = True
                return
            cand_key = (
                cur_weight,
                len(cur_indices),
                tuple(-i for i in cur_indices),
            )
            if cand_key > best_key:
                best_key = cand_key
                best_indices = list(cur_indices)
            rem_slots = slots - len(cur_indices)
            if rem_slots <= 0 or idx >= count:
                return
            if cur_weight + optimisticAdd(idx, rem_slots) < best_key[0]:
                return
            if not cls._locksConflict(lock_sets[idx], used):
                cur_indices.append(idx)
                dfs(
                    idx + 1,
                    used | lock_sets[idx],
                    cur_weight + weights[idx],
                    cur_indices,
                )
                cur_indices.pop()
                if budget_hit:
                    return
            dfs(idx + 1, used, cur_weight, cur_indices)

        dfs(0, frozenset(), 0, [])
        return best_indices, ("exact_capped" if budget_hit else "exact")

    @classmethod
    def _cardProjects(cls, card: Mapping[str, Any]) -> Set[str]:
        """Extract normalized project slugs for card filtering."""
        raw_tp = card.get("target_projects")
        if raw_tp:
            return set(WorkCardCodec.normalizeProjects(raw_tp))
        raw_locks = [
            scope
            for scope in (card.get("lock_scopes") or ())
            if scope != cls.GENERAL_LOCK_SCOPE
        ]
        return set(WorkCardCodec.normalizeProjects(raw_locks))

    @classmethod
    def _solveOrderedSubset(
        cls, ordered: Sequence[Mapping[str, Any]], slots: int
    ) -> Tuple[List[int], str]:
        """Solve up to slots disjoint indices from weight-sorted cards."""
        if not ordered or slots <= 0:
            return [], "exact"
        if len(ordered) <= cls.EXACT_SOLVER_LIMIT:
            return cls._branchAndBound(ordered, slots)
        return cls._greedyFallback(ordered, slots), "greedy"

    @classmethod
    def solveWave(
        cls,
        ready_cards: Sequence[Mapping[str, Any]],
        slots: int = DEFAULT_SLOTS,
        exclude_ids: Iterable[str] = (),
        include_projects: Optional[Sequence[str] | str] = None,
        exclude_projects: Optional[Sequence[str] | str] = None,
    ) -> Dict[str, Any]:
        """Compute up to slots disjoint ready cards with project backfill."""
        if slots < 1:
            raise ValueError(f"slots must be >= 1, got {slots!r}")
        excluded = {str(x).strip() for x in exclude_ids if str(x).strip()}
        incl_projs = set(WorkCardCodec.normalizeProjects(include_projects))
        excl_projs = set(WorkCardCodec.normalizeProjects(exclude_projects))
        eligible = [
            dict(c)
            for c in ready_cards
            if c.get("readiness", "ready") == "ready"
            and str(c.get("id") or "") not in excluded
            and not (excl_projs and (cls._cardProjects(c) & excl_projs))
        ]
        ordered = sorted(
            eligible,
            key=lambda c: (-int(c.get("weight", 0)), str(c.get("id", ""))),
        )
        if not ordered:
            return {
                "slots": slots, "solver": "exact", "total_weight": 0,
                "ready_candidates": 0, "selected": [],
                "skipped_lock_conflicts": [],
            }

        if incl_projs:
            pref = [c for c in ordered if cls._cardProjects(c) & incl_projs]
            rest = [c for c in ordered if not (cls._cardProjects(c) & incl_projs)]
            p1_idx, mode1 = cls._solveOrderedSubset(pref, slots)
            selected = [pref[i] for i in p1_idx]
            selected_locks: Set[str] = {
                lk for card in selected for lk in card["lock_scopes"]
            }
            rem_slots = slots - len(selected)
            mode2 = "exact"
            if rem_slots > 0 and rest:
                avail_rest = [
                    c
                    for c in rest
                    if not cls._locksConflict(set(c["lock_scopes"]), selected_locks)
                ]
                p2_idx, mode2 = cls._solveOrderedSubset(avail_rest, rem_slots)
                for idx in p2_idx:
                    selected.append(avail_rest[idx])
                    selected_locks.update(avail_rest[idx]["lock_scopes"])
            modes = {mode1, mode2}
            solver_mode = (
                "greedy"
                if "greedy" in modes
                else ("exact_capped" if "exact_capped" in modes else "exact")
            )
        else:
            chosen_idx, solver_mode = cls._solveOrderedSubset(ordered, slots)
            selected = [ordered[i] for i in chosen_idx]
            selected_locks = {
                lk for card in selected for lk in card["lock_scopes"]
            }

        chosen_ids = {str(c.get("id") or "") for c in selected}
        conflicts: List[Dict[str, Any]] = []
        for card in ordered:
            if str(card.get("id") or "") in chosen_ids:
                continue
            cand_locks = set(card["lock_scopes"])
            if cls._locksConflict(cand_locks, selected_locks):
                direct = cand_locks & selected_locks
                overlap = sorted(direct) if direct else [cls.GENERAL_LOCK_SCOPE]
                conflicts.append({"id": card["id"], "overlap": overlap})

        return {
            "slots": slots,
            "solver": solver_mode,
            "total_weight": sum(int(c["weight"]) for c in selected),
            "ready_candidates": len(ordered),
            "selected": selected,
            "skipped_lock_conflicts": conflicts,
        }

    def selectNextWave(
        self,
        slots: int = DEFAULT_SLOTS,
        work_dir: Optional[Path | str] = None,
        exclude_ids: Iterable[str] = (),
        include_projects: Optional[Sequence[str] | str] = None,
        exclude_projects: Optional[Sequence[str] | str] = None,
    ) -> Dict[str, Any]:
        """Scan work_dir and solve the next N-slot mutually disjoint wave."""
        scan = self.scanCards(work_dir=work_dir)
        ready = [c for c in scan["cards"] if c["readiness"] == "ready"]
        wave = self.solveWave(
            ready,
            slots=slots,
            exclude_ids=exclude_ids,
            include_projects=include_projects,
            exclude_projects=exclude_projects,
        )
        return {
            "ok": True,
            "work_dir": scan["work_dir"],
            "counts": scan["counts"],
            **wave,
        }

    @staticmethod
    def _cleanCell(raw: Any, max_chars: int = 72) -> str:
        """Sanitize table cell text with zero backticks, pipes, or newlines."""
        text = str(raw if raw is not None else "")
        text = text.replace("`", "").replace("|", "/").replace("\r", " ")
        text = " ".join(text.replace("\n", " ").split())
        if len(text) > max_chars:
            return text[: max_chars - 3].rstrip() + "..."
        return text

    @classmethod
    def renderIndexMarkdown(
        cls,
        scan_result: Mapping[str, Any],
        wave_result: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Render a concise, token-lean, zero-backtick WORK_INDEX.md overview."""
        counts = scan_result.get("counts") or {}
        cards = scan_result.get("cards") or []
        lines: List[str] = [
            "# Work Portfolio Index",
            "",
            (
                f"Active: {counts.get('active_total', 0)} | "
                f"Ready: {counts.get('ready', 0)} | "
                f"Blocked: {counts.get('blocked', 0)} | "
                f"In Progress: {counts.get('in_progress', 0)} | "
                f"Completed: {counts.get('completed_total', 0)}"
            ),
            "",
        ]
        if wave_result is not None:
            selected = wave_result.get("selected") or []
            slots = wave_result.get("slots", cls.DEFAULT_SLOTS)
            ids_str = ", ".join(c["id"] for c in selected) or "none"
            lines.extend(
                [
                    f"## Recommended Wave ({len(selected)}/{slots} slots)",
                    "",
                    f"- Selected: {cls._cleanCell(ids_str, max_chars=120)}",
                    f"- Total Weight: {wave_result.get('total_weight', 0)}",
                    "",
                ]
            )

        lines.extend(
            [
                "## Active Work Cards",
                "",
                "| ID | Pri | Mod | State | Projects | Locks | Blockers | Title |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        if not cards:
            lines.append("| (none) | - | - | - | - | - | - | No active cards |")
        else:
            for card in cards:
                projs = ",".join(card.get("target_projects") or []) or "general"
                locks = ",".join(card.get("lock_scopes") or [])
                blockers = ",".join(card.get("unsatisfied_after") or []) or "-"
                row = [
                    cls._cleanCell(card.get("id"), 32),
                    cls._cleanCell(card.get("priority"), 10),
                    cls._cleanCell(card.get("modality"), 12),
                    cls._cleanCell(card.get("readiness"), 12),
                    cls._cleanCell(projs, 24),
                    cls._cleanCell(locks, 28),
                    cls._cleanCell(blockers, 28),
                    cls._cleanCell(card.get("title"), 60),
                ]
                lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines) + "\n"

    def compileIndex(
        self,
        work_dir: Optional[Path | str] = None,
        output_path: Optional[Path | str] = None,
        write: bool = True,
        slots: int = DEFAULT_SLOTS,
    ) -> Dict[str, Any]:
        """Scan active cards, solve top wave, and compile WORK_INDEX.md."""
        scan = self.scanCards(work_dir=work_dir)
        wdir = Path(scan["work_dir"])
        ready = [c for c in scan["cards"] if c["readiness"] == "ready"]
        wave = self.solveWave(ready, slots=slots)
        markdown = self.renderIndexMarkdown(scan, wave_result=wave)
        target = (
            Path(output_path).expanduser().resolve()
            if output_path is not None
            else (wdir / self.INDEX_FILENAME)
        )
        changed = False
        if write:
            changed = workspace.AtomicFileWriter.writeTextAtomic(
                target, markdown, normalize_newlines=True
            )
        return {
            "ok": True,
            "work_dir": str(wdir),
            "output_path": str(target),
            "written": bool(write),
            "changed": bool(changed),
            "counts": scan["counts"],
            "wave": wave,
            "markdown": markdown,
        }
