"""CLI planner for --affected impact targeting and --slowest N timing reports."""

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .IncrementalTestImpactResolver import IncrementalTestImpactResolver
from .TestClassScheduler import TestClassScheduler
from .TestLineFormatter import TestLineFormatter


class CliTestPlanner:
    """Plans --affected test specs and formats <= 80-col --slowest N reports."""

    FORMAL_PROJECT_DIRS: Tuple[str, ...] = ("bin", "data", "docs", "lib", "tests")
    MAX_ROW_COLS: int = 80
    LABEL_COL_WIDTH: int = 62

    @classmethod
    def parseAffectedPaths(cls, raw_items: Optional[Sequence[Any]]) -> List[str]:
        """Parse space- or comma-separated --affected path arguments into POSIX rels."""
        parsed: List[str] = []
        seen: set[str] = set()
        for item in raw_items or ():
            chunks = item if isinstance(item, (list, tuple)) else [item]
            for chunk in chunks:
                for token in str(chunk or "").replace(",", " ").split():
                    clean = token.strip().strip("'").strip('"').replace("\\", "/")
                    while clean.startswith("./"):
                        clean = clean[2:]
                    clean = clean.rstrip("/")
                    if clean and clean not in seen:
                        seen.add(clean)
                        parsed.append(clean)
        return parsed

    @classmethod
    def validateSlowestLimit(cls, raw_limit: Optional[Any]) -> Optional[int]:
        """Validate optional --slowest N limit requiring an integer >= 1."""
        if raw_limit is None:
            return None
        if isinstance(raw_limit, bool):
            raise ValueError("Invalid --slowest value: must be an integer >= 1.")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid --slowest value: must be an integer >= 1.") from exc
        if limit < 1:
            raise ValueError(f"Invalid --slowest value {limit}: must be >= 1.")
        return limit

    @classmethod
    def discoverFormalProjects(cls, projects_root: Path) -> List[str]:
        """Return sorted formal sibling project slugs under projects_root."""
        root = Path(projects_root).expanduser().resolve()
        if not root.is_dir():
            return []
        return sorted(
            child.name
            for child in root.iterdir()
            if child.is_dir()
            and not child.name.startswith((".", "_"))
            and all((child / req).is_dir() for req in cls.FORMAL_PROJECT_DIRS)
        )

    @classmethod
    def inferAffectedProjects(
        cls,
        projects_root: Path,
        changed_paths: Sequence[str],
        explicit_projects: Optional[Sequence[str]] = None,
        all_projects: bool = False,
    ) -> List[str]:
        """Infer formal target projects from changed_paths when projects are omitted."""
        formal = cls.discoverFormalProjects(projects_root)
        formal_set = set(formal)
        if all_projects:
            return formal
        if explicit_projects:
            chosen: List[str] = []
            for raw_p in explicit_projects:
                slug = str(raw_p or "").strip().strip("/")
                if slug and slug not in chosen:
                    chosen.append(slug)
            return chosen
        inferred: List[str] = []
        expand_all = False
        for rel in changed_paths:
            if "/" not in rel or rel.startswith(("config/", "core/")):
                expand_all = True
                break
            head = rel.split("/", 1)[0]
            if head in formal_set and head not in inferred:
                inferred.append(head)
        return formal if expand_all else inferred

    @classmethod
    def planAffectedSpecs(
        cls,
        projects_root: Path,
        raw_affected: Sequence[Any],
        explicit_projects: Optional[Sequence[str]] = None,
        all_projects: bool = False,
    ) -> Dict[str, Any]:
        """Resolve --affected paths into run_tests project_specs and escalation notices."""
        root = Path(projects_root).expanduser().resolve()
        changed_paths = cls.parseAffectedPaths(raw_affected)
        target_projects = cls.inferAffectedProjects(
            root,
            changed_paths,
            explicit_projects=explicit_projects,
            all_projects=all_projects,
        )
        if not target_projects:
            return {
                "changed_files": changed_paths,
                "mode": "full",
                "projects": {},
                "project_specs": [],
                "notices": [],
            }
        resolver = IncrementalTestImpactResolver(root)
        plan = resolver.resolve(changed_paths, target_projects)
        project_specs: List[Dict[str, Any]] = []
        notices: List[str] = []
        for proj in target_projects:
            impact = plan["projects"].get(proj) or {"mode": "full", "reason": "unknown"}
            is_full = impact.get("mode") != "incremental"
            py_targets = [] if is_full else list(impact.get("py_tests") or [])
            js_targets = [] if is_full else list(impact.get("js_tests") or [])
            project_specs.append(
                {
                    "project": proj,
                    "project_root": (root / proj).resolve(),
                    "full_project": is_full,
                    "only_py_targets": py_targets,
                    "only_js_targets": js_targets,
                }
            )
            if is_full:
                reason = str(impact.get("reason") or "full_suite")
                notices.append(f"[AFFECTED] mxy.{proj}: escalated to full suite ({reason})\n")
            else:
                cnt = len(py_targets) + len(js_targets)
                notices.append(f"[AFFECTED] mxy.{proj}: {cnt} impacted test file(s)\n")
        return {
            "changed_files": changed_paths,
            "mode": str(plan.get("mode") or "full"),
            "projects": plan.get("projects") or {},
            "project_specs": project_specs,
            "notices": notices,
        }

    @classmethod
    def _formatRankedSection(
        cls, title: str, entries: Sequence[Tuple[str, int]], limit: int
    ) -> List[str]:
        """Render one <= 80-col ranked slowest section."""
        ranked = sorted(
            ((str(lbl), int(us)) for lbl, us in entries if str(lbl).strip() and int(us) > 0),
            key=lambda pair: (-pair[1], pair[0]),
        )[:limit]
        if not ranked:
            return []
        lines = [f"=== {title} ({len(ranked)}) ==="[: cls.MAX_ROW_COLS]]
        for idx, (label, us) in enumerate(ranked, 1):
            dur_s = TestClassScheduler.formatDurationUs(us)
            elided = TestLineFormatter.middle_elide(label, cls.LABEL_COL_WIDTH)
            row = f"{idx:>2}. {elided:<{cls.LABEL_COL_WIDTH}} ... {dur_s:>7}"
            lines.append(row[: cls.MAX_ROW_COLS])
        return lines

    @classmethod
    def formatSlowestReport(
        cls,
        limit: int,
        class_timings: Mapping[str, int],
        method_timings: Sequence[Tuple[str, int]] = (),
    ) -> str:
        """Format a deterministic <= 80-col top-N slowest classes and tests report."""
        eff_limit = cls.validateSlowestLimit(limit)
        assert eff_limit is not None
        out_lines: List[str] = []
        class_rows = cls._formatRankedSection(
            "Slowest test classes",
            [(str(k), int(v)) for k, v in (class_timings or {}).items()],
            eff_limit,
        )
        method_rows = cls._formatRankedSection(
            "Slowest test methods",
            list(method_timings or ()),
            eff_limit,
        )
        out_lines.extend(class_rows)
        out_lines.extend(method_rows)
        if not out_lines:
            return ""
        return "\n".join(out_lines) + "\n"
