"""Card inspection and validated creation collaborator for mxy work."""

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.core import workspace  # AtomicFileWriter, BaseWorkspacePaths

from .WorkCardCodec import WorkCardCodec
from .WorkIndexCompiler import WorkIndexCompiler


class WorkCardCatalog:
    """Inspects work cards and creates validated active cards atomically."""

    WORK_DIR_NAME: str = WorkIndexCompiler.WORK_DIR_NAME
    VALID_STATUSES: frozenset = frozenset(
        WorkIndexCompiler.READY_STATUSES
        | WorkIndexCompiler.IN_PROGRESS_STATUSES
        | WorkIndexCompiler.DONE_STATUSES
        | {"blocked", "draft", "paused"}
    )
    VALID_MODALITIES: frozenset = frozenset(
        {
            "sprint",
            "direct",
            "direct_patch",
            "codemod",
            "hybrid",
            "migration",
            "codegen",
            "autofix",
            "local_farm",
            "agy",
            "ops",
            "design",
            "corpus",
            "audit",
        }
    )

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind zero-CWD workspace root and optional work directory override."""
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
        self._compiler = WorkIndexCompiler(
            projects_root=self.projects_root,
            work_dir=self._explicit_work_dir,
            environ=environ,
        )

    def resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path:
        """Resolve work portfolio root defaulting to config/local/work."""
        if work_dir is not None:
            return Path(work_dir).expanduser().resolve()
        if self._explicit_work_dir is not None:
            return self._explicit_work_dir
        return self.base_paths.localConfigDir(self.WORK_DIR_NAME)

    @classmethod
    def _iterCardFiles(cls, work_dir: Path) -> List[Tuple[str, Path]]:
        """Collect (tree_kind, path) pairs across active, completed, and done."""
        found: List[Tuple[str, Path]] = []
        for tree_name in ("active", "completed", "done"):
            root = work_dir / tree_name
            if not root.is_dir():
                continue
            for md_path in sorted(root.rglob("*.md")):
                rel_parts = md_path.relative_to(root).parts
                if any(part.startswith(".") for part in rel_parts):
                    continue
                found.append((tree_name, md_path))
        return found

    @classmethod
    def _loadParsedCard(
        cls, file_path: Path, work_dir: Path, tree_name: str
    ) -> Dict[str, Any]:
        """Parse one work card file returning inferred metadata and body."""
        raw_text = file_path.read_text(encoding="utf-8")
        raw_meta, body = WorkCardCodec.parseCard(raw_text)
        rel_path = file_path.relative_to(work_dir).as_posix()
        meta = WorkCardCodec.inferMeta(raw_meta, body, rel_path=rel_path)
        return {
            "tree": tree_name,
            "file_path": str(file_path),
            "rel_path": rel_path,
            "meta": meta,
            "body": body,
        }

    def findCard(
        self,
        work_id: str,
        work_dir: Optional[Path | str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Locate a card by canonical ID across active and completed trees."""
        norm_id = WorkCardCodec.normalizeId(work_id)
        target_keys: Set[str] = set(WorkCardCodec.canonicalIdKeys(norm_id))
        wdir = self.resolveWorkDir(work_dir)
        for tree_name, md_path in self._iterCardFiles(wdir):
            parsed = self._loadParsedCard(md_path, wdir, tree_name)
            card_keys = set(
                WorkCardCodec.canonicalIdKeys(str(parsed["meta"]["id"]))
            )
            if card_keys & target_keys:
                return parsed
        return None

    def showCard(
        self,
        work_id: str,
        work_dir: Optional[Path | str] = None,
    ) -> Dict[str, Any]:
        """Load full metadata, locks, blockers, and body prose for work_id."""
        wdir = self.resolveWorkDir(work_dir)
        found = self.findCard(work_id, work_dir=wdir)
        if found is None:
            raise FileNotFoundError(
                f"Work card not found: {work_id} (in {wdir})"
            )
        meta = dict(found["meta"])
        locks = WorkIndexCompiler.expandLockScopes(meta["target_projects"])
        weight = WorkIndexCompiler.priorityWeight(meta["priority"])
        readiness = "done" if found["tree"] != "active" else "ready"
        unsatisfied: List[str] = []

        if found["tree"] == "active":
            scan = self._compiler.scanCards(work_dir=wdir)
            for item in scan["cards"]:
                if item.get("rel_path") == found["rel_path"]:
                    readiness = str(item.get("readiness") or readiness)
                    unsatisfied = list(item.get("unsatisfied_after") or [])
                    break

        return {
            "ok": True,
            "id": meta["id"],
            "title": meta["title"],
            "status": meta["status"],
            "priority": meta["priority"],
            "weight": weight,
            "modality": meta["modality"],
            "target_projects": list(meta["target_projects"]),
            "lock_scopes": locks,
            "after": list(meta["after"]),
            "unsatisfied_after": unsatisfied,
            "readiness": readiness,
            "tree": found["tree"],
            "rel_path": found["rel_path"],
            "file_path": found["file_path"],
            "work_dir": str(wdir),
            "body": found["body"],
        }

    @classmethod
    def _validateInputs(
        cls,
        work_id: str,
        title: str,
        target_projects: Sequence[str] | str,
        priority: str,
        modality: str,
        status: str,
        after: Sequence[str] | str,
    ) -> Dict[str, Any]:
        """Validate and normalize frontmatter fields for a new work card."""
        clean_id = WorkCardCodec.normalizeId(work_id)
        clean_title = " ".join(str(title or "").replace("`", "").split())
        if not clean_title:
            raise ValueError("title must be non-empty")
        clean_status = str(status or WorkCardCodec.DEFAULT_STATUS).strip().lower()
        if clean_status not in cls.VALID_STATUSES:
            raise ValueError(f"Unsupported work card status: {status!r}")
        clean_mod = str(modality or WorkCardCodec.DEFAULT_MODALITY).strip().lower()
        if clean_mod not in cls.VALID_MODALITIES:
            raise ValueError(f"Unsupported work card modality: {modality!r}")
        projects = WorkCardCodec.normalizeProjects(target_projects)
        deps = WorkCardCodec.normalizeDeps(after)
        return WorkCardCodec.normalizeMeta(
            {
                "id": clean_id,
                "title": clean_title,
                "status": clean_status,
                "priority": str(priority or WorkCardCodec.DEFAULT_PRIORITY).strip(),
                "modality": clean_mod,
                "target_projects": projects,
                "after": deps,
            }
        )

    @staticmethod
    def _buildCardBody(
        meta: Mapping[str, Any], body: str = "", goal: str = ""
    ) -> str:
        """Build default work card Markdown body when explicit body is empty."""
        clean_body = WorkCardCodec.normalizeLf(body or "").strip()
        if clean_body:
            return clean_body + "\n"
        lines: List[str] = [
            f"### Work Item {meta['id']}: {meta['title']}",
            "",
        ]
        clean_goal = " ".join(str(goal or "").split())
        if clean_goal:
            lines.append(f"- **Goal:** {clean_goal}")
        else:
            lines.append(f"- **Goal:** {meta['title']}")
        return "\n".join(lines) + "\n"

    def addCard(
        self,
        work_id: str,
        title: str,
        *,
        target_projects: Sequence[str] | str = (),
        priority: str = WorkCardCodec.DEFAULT_PRIORITY,
        modality: str = WorkCardCodec.DEFAULT_MODALITY,
        status: str = WorkCardCodec.DEFAULT_STATUS,
        after: Sequence[str] | str = (),
        body: str = "",
        goal: str = "",
        overwrite: bool = False,
        work_dir: Optional[Path | str] = None,
        recompile_index: bool = True,
    ) -> Dict[str, Any]:
        """Create a validated active work card and recompile WORK_INDEX.md."""
        wdir = self.resolveWorkDir(work_dir)
        meta = self._validateInputs(
            work_id, title, target_projects, priority, modality, status, after
        )
        existing = self.findCard(meta["id"], work_dir=wdir)
        if existing is not None and not overwrite:
            raise ValueError(
                f"Work card {meta['id']} already exists at {existing['rel_path']} "
                "(pass overwrite=True to replace)"
            )

        rel_path = WorkCardCodec.resolveBucketRelPath(
            meta["id"], meta["target_projects"]
        )
        dest_path = wdir / rel_path
        card_body = self._buildCardBody(meta, body=body, goal=goal)
        rendered = WorkCardCodec.renderCard(meta, card_body)
        workspace.AtomicFileWriter.writeTextAtomic(
            dest_path, rendered, normalize_newlines=True
        )

        removed_old: Optional[str] = None
        if existing is not None and existing["tree"] == "active":
            old_path = Path(existing["file_path"])
            if old_path.resolve() != dest_path.resolve() and old_path.is_file():
                old_path.unlink()
                removed_old = existing["rel_path"]

        index_info: Optional[Dict[str, Any]] = None
        if recompile_index:
            index_info = self._compiler.compileIndex(work_dir=wdir, write=True)

        return {
            "ok": True,
            "id": meta["id"],
            "rel_path": rel_path,
            "file_path": str(dest_path),
            "work_dir": str(wdir),
            "overwritten": existing is not None,
            "removed_old_rel": removed_old,
            "meta": meta,
            "lock_scopes": WorkIndexCompiler.expandLockScopes(
                meta["target_projects"]
            ),
            "index_output": index_info["output_path"] if index_info else None,
            "index_changed": bool(index_info["changed"]) if index_info else False,
        }

    @classmethod
    def formatShowReport(cls, detail: Mapping[str, Any]) -> str:
        """Render full card metadata, lock scopes, blockers, and body prose."""
        projs = ",".join(detail.get("target_projects") or []) or "general"
        locks = ",".join(detail.get("lock_scopes") or [])
        after = ",".join(detail.get("after") or []) or "none"
        missing = ",".join(detail.get("unsatisfied_after") or []) or "none"
        lines: List[str] = [
            f"[OK] Work Card {detail.get('id')} ({detail.get('readiness')})",
            f"  title    : {detail.get('title')}",
            (
                f"  status   : {detail.get('status')} | "
                f"priority={detail.get('priority')} "
                f"(weight={detail.get('weight', 0)}) | "
                f"modality={detail.get('modality')}"
            ),
            f"  projects : {projs} | locks={locks}",
            f"  after    : {after} | missing_blockers={missing}",
            f"  path     : {detail.get('rel_path')} ({detail.get('tree')})",
            "---",
        ]
        body_text = str(detail.get("body") or "").rstrip("\n")
        if body_text:
            lines.append(body_text)
        return "\n".join(lines)

    @classmethod
    def formatAddReport(cls, result: Mapping[str, Any]) -> str:
        """Render a concise ASCII receipt for a newly created work card."""
        meta = result.get("meta") or {}
        locks = ",".join(result.get("lock_scopes") or [])
        verb = "Updated" if result.get("overwritten") else "Created"
        lines: List[str] = [
            f"[OK] {verb} work card {result.get('id')}",
            f"  path    : {result.get('rel_path')}",
            (
                f"  meta    : priority={meta.get('priority')} "
                f"modality={meta.get('modality')} "
                f"status={meta.get('status')} locks={locks}"
            ),
        ]
        if result.get("index_output"):
            lines.append(f"  index   : {result.get('index_output')}")
        return "\n".join(lines)
