"""Per-project semantic version parity checker and programmatic patch bumper."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter, BaseWorkspacePaths, ProjectVersionManager
from .FileAttributionLedger import FileAttributionLedger
from .SprintStateLedger import SprintStateLedger
from .WorkspacePaths import WorkspacePaths


class ProjectSemverBumper:
    """Checks and bumps independent intra-project SemVer targets safely."""

    SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
    SAFE_PROJ_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
    BRIDGE_VER_RE = re.compile(
        r"^([ \t]*BRIDGE_VERSION(?:\s*:[^=\n]+)?\s*=\s*['\"])([^'\"]+)(['\"])",
        re.MULTILINE,
    )
    GEMX_STATIC_RE = re.compile(
        r"^([ \t]*static\s+FALLBACK_VERSION\s*=\s*['\"])([^'\"]+)(['\"])",
        re.MULTILINE,
    )
    GEMX_FALLBACK_RE = re.compile(
        r"(GemxConfig\.FALLBACK_VERSION\s*=\s*['\"])([^'\"]+)(['\"])"
    )
    COMPACTOR_STATIC_RE = re.compile(
        r"^([ \t]*static\s+VERSION\s*=\s*['\"])([^'\"]+)(['\"])",
        re.MULTILINE,
    )
    CORE_PROJECTS: Tuple[str, ...] = ("tasks", "chatx")
    OPTIONAL_MV3_PROJECTS: Tuple[str, ...] = ("compactorx", "audio")
    BUILTIN_TARGETS: Dict[str, Tuple[Tuple[str, str], ...]] = {
        "tasks": (
            ("tasks/lib/python/mxy/tasks/HodoBridgeHandler.py", "bridge_version"),
        ),
        "chatx": (
            ("chatx/lib/javascript/mxy/chatx/GemxConfig.js", "gemx_fallback"),
            ("chatx/manifest.json", "json_version"),
            ("chatx/package.json", "json_version"),
            ("chatx/data/gemx_defaults.json", "json_version"),
        ),
        "compactorx": (
            (
                "compactorx/lib/javascript/mxy/compactorx/CompactorConfig.js",
                "compactor_version",
            ),
            ("compactorx/manifest.json", "json_version"),
            ("compactorx/package.json", "json_version"),
        ),
        "audio": (
            ("audio/manifest.json", "json_version"),
            ("audio/package.json", "json_version"),
        ),
    }
    NON_IMPL_SPRINT_KINDS = frozenset({"design", "corpus", "audit"})
    SUBSTANTIVE_SUBDIRS = frozenset({"lib", "bin", "ext", "web"})
    SUBSTANTIVE_ROOT_FILES = frozenset({"manifest.json", "package.json"})
    SUBSTANTIVE_DATA_LEAVES = frozenset(
        {"gemx_defaults.json", "prompts_catalog.json"}
    )

    def __init__(self, paths_or_root: WorkspacePaths | Path | str) -> None:
        """Bind WorkspacePaths or PROJECTS_ROOT for zero-CWD version operations."""
        if isinstance(paths_or_root, WorkspacePaths):
            self.paths = paths_or_root
        else:
            root = Path(paths_or_root).expanduser().resolve()
            self.paths = WorkspacePaths(projects_root=root, domain_project="tasks")
        self.projects_root: Path = self.paths.projects_root

    @classmethod
    def incrementSemver(cls, version: str, part: str = "patch") -> str:
        """Increment a valid X.Y.Z SemVer string by patch or minor."""
        parsed = workspace.ProjectVersionManager.parseSemver(version)
        if parsed is None:
            raise ValueError(f"Invalid semantic version: {version!r}")
        clean_part = str(part or "").strip().lower()
        maj, minor, patch = parsed
        if clean_part == "patch":
            return f"{maj}.{minor}.{patch + 1}"
        if clean_part == "minor":
            return f"{maj}.{minor + 1}.0"
        raise ValueError(
            f"Unsupported bump part {part!r}; expected 'patch' or 'minor'."
        )

    @classmethod
    def _inferKind(cls, rel_path: str) -> str:
        """Infer version target parser kind from a workspace-relative path."""
        if rel_path.endswith("HodoBridgeHandler.py"):
            return "bridge_version"
        if rel_path.endswith("GemxConfig.js"):
            return "gemx_fallback"
        if rel_path.endswith("CompactorConfig.js"):
            return "compactor_version"
        return "json_version"

    def _validateProject(self, project: str) -> str:
        """Validate a formal project slug and ensure its directory exists."""
        clean = str(project or "").strip()
        if not self.SAFE_PROJ_RE.match(clean):
            raise ValueError(f"Invalid project slug: {project!r}")
        proj_dir = workspace.BaseWorkspacePaths.resolveContainedPath(
            self.projects_root, clean
        )
        if proj_dir is None or not proj_dir.is_dir():
            raise FileNotFoundError(f"Project directory not found: {clean!r}")
        return clean

    def resolveProjectTargets(self, project: str) -> List[Dict[str, str]]:
        """Return deduplicated intra-project version targets strictly under proj/."""
        clean = self._validateProject(project)
        prefix = f"{clean}/"
        targets: List[Dict[str, str]] = []
        seen: set[str] = set()

        def _add(rel: str, kind: Optional[str] = None) -> None:
            norm = rel.strip().replace("\\", "/").lstrip("/")
            if not norm.startswith(prefix) or norm in seen:
                return
            if (self.projects_root / norm).is_file():
                seen.add(norm)
                targets.append({"path": norm, "kind": kind or self._inferKind(norm)})

        manifest_rel = f"{clean}/project.json"
        _add(manifest_rel, "json_version")
        m_path = self.projects_root / manifest_rel
        if m_path.is_file():
            try:
                raw_m = json.loads(m_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw_m = {}
            if isinstance(raw_m, dict) and isinstance(
                raw_m.get("version_targets"), list
            ):
                for item in raw_m["version_targets"]:
                    if isinstance(item, str):
                        _add(item)
                    elif isinstance(item, Mapping):
                        _add(str(item.get("path") or ""), str(item.get("kind") or ""))

        for rel, kind in self.BUILTIN_TARGETS.get(clean, ()):
            _add(rel, kind)
        for leaf in ("manifest.json", "package.json"):
            _add(f"{clean}/{leaf}", "json_version")
        return targets

    def _readSingleTarget(self, rel_path: str, kind: str) -> Optional[str]:
        """Extract current version string from one intra-project target file."""
        abs_p = workspace.BaseWorkspacePaths.resolveContainedPath(
            self.projects_root, rel_path
        )
        if abs_p is None or not abs_p.is_file():
            return None
        try:
            text = abs_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        if kind == "bridge_version":
            m = self.BRIDGE_VER_RE.search(text)
            return m.group(2).strip() if m else None
        if kind == "gemx_fallback":
            matches = self.GEMX_FALLBACK_RE.findall(text)
            if matches:
                return matches[-1][1].strip()
            m_st = self.GEMX_STATIC_RE.search(text)
            return m_st.group(2).strip() if m_st else None
        if kind == "compactor_version":
            m_c = self.COMPACTOR_STATIC_RE.search(text)
            return m_c.group(2).strip() if m_c else None
        try:
            obj = json.loads(text)
        except ValueError:
            return None
        val = obj.get("version") if isinstance(obj, dict) else None
        return val.strip() if isinstance(val, str) and val.strip() else None

    def _writeSingleTarget(self, rel_path: str, kind: str, new_ver: str) -> bool:
        """Atomically write new_ver to one intra-project target file."""
        abs_p = workspace.BaseWorkspacePaths.resolveContainedPath(
            self.projects_root, rel_path
        )
        if abs_p is None or not abs_p.is_file():
            return False
        raw = abs_p.read_text(encoding="utf-8")
        if kind == "bridge_version":
            nxt, n_sub = self.BRIDGE_VER_RE.subn(rf"\g<1>{new_ver}\g<3>", raw)
            if n_sub == 0:
                raise ValueError(f"BRIDGE_VERSION assignment not found in {rel_path}")
            if nxt != raw:
                workspace.AtomicFileWriter.writeTextAtomic(abs_p, nxt)
            return True
        if kind == "gemx_fallback":
            nxt, _ = self.GEMX_STATIC_RE.subn(rf"\g<1>{new_ver}\g<3>", raw, count=1)
            matches = list(self.GEMX_FALLBACK_RE.finditer(nxt))
            if matches:
                last = matches[-1]
                rep = f"{last.group(1)}{new_ver}{last.group(3)}"
                nxt = nxt[: last.start()] + rep + nxt[last.end() :]
            if nxt != raw:
                workspace.AtomicFileWriter.writeTextAtomic(abs_p, nxt)
            return True
        if kind == "compactor_version":
            nxt, c_sub = self.COMPACTOR_STATIC_RE.subn(
                rf"\g<1>{new_ver}\g<3>", raw, count=1
            )
            if c_sub == 0:
                return False
            if nxt != raw:
                workspace.AtomicFileWriter.writeTextAtomic(abs_p, nxt)
            return True
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError(f"Expected JSON object in {rel_path}")
        obj["version"] = new_ver
        workspace.AtomicFileWriter.writeJsonAtomic(abs_p, obj, indent=2)
        return True

    @classmethod
    def selectHighestSemver(cls, versions: Iterable[Optional[str]]) -> Optional[str]:
        """Return highest parsed X.Y.Z SemVer string from versions, or None."""
        best_ver: Optional[str] = None
        best_tuple: Optional[Tuple[int, int, int]] = None
        for raw in versions:
            clean = str(raw or "").strip()
            if not clean:
                continue
            parsed = workspace.ProjectVersionManager.parseSemver(clean)
            if parsed is None:
                continue
            norm = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
            if best_tuple is None or parsed > best_tuple:
                best_tuple = parsed
                best_ver = clean if cls.SEMVER_RE.match(clean) else norm
        return best_ver

    def readProjectVersions(self, project: str) -> Dict[str, Optional[str]]:
        """Read current version values across project's intra-project targets."""
        found: Dict[str, Optional[str]] = {}
        for item in self.resolveProjectTargets(project):
            found[item["path"]] = self._readSingleTarget(item["path"], item["kind"])
        return found

    def checkProjectParity(
        self, project: str, expected_version: Optional[str] = None
    ) -> Dict[str, Any]:
        """Verify intra-project version parity for one project independently."""
        clean = self._validateProject(project)
        versions = self.readProjectVersions(clean)
        exp_clean: Optional[str] = None
        if expected_version is not None:
            exp_clean = str(expected_version).strip().lstrip("vV")
            if workspace.ProjectVersionManager.parseSemver(exp_clean) is None:
                raise ValueError(f"Invalid semantic version: {expected_version!r}")
        manifest_ver = versions.get(f"{clean}/project.json")
        if exp_clean is not None:
            target = exp_clean
        elif (
            manifest_ver is not None
            and workspace.ProjectVersionManager.parseSemver(manifest_ver) is not None
        ):
            target = manifest_ver
        else:
            target = self.selectHighestSemver(versions.values())
        ok_semver = bool(
            target and workspace.ProjectVersionManager.parseSemver(target) is not None
        )
        mismatches = (
            [f"{rel}={val}" for rel, val in versions.items() if val != target]
            if ok_semver
            else [f"{rel}={val}" for rel, val in versions.items()]
        )
        return {
            "ok": ok_semver and bool(versions) and len(mismatches) == 0,
            "project": clean,
            "version": target,
            "targets": versions,
            "mismatches": mismatches,
        }

    def checkWorkspaceParity(
        self,
        projects: Optional[Sequence[str]] = None,
        include_optional_mv3: bool = False,
        expected_version: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Verify intra-project parity across selected projects independently."""
        if projects:
            scope = [str(p).strip() for p in projects if str(p).strip()]
        else:
            candidates: List[str] = list(self.CORE_PROJECTS)
            if include_optional_mv3:
                candidates.extend(self.OPTIONAL_MV3_PROJECTS)
            scope = [
                p
                for p in candidates
                if (self.projects_root / p).is_dir()
                and bool(self.resolveProjectTargets(p))
            ]
        results: Dict[str, Dict[str, Any]] = {}
        failed: List[str] = []
        for proj in scope:
            res = self.checkProjectParity(proj, expected_version=expected_version)
            results[proj] = res
            if not res["ok"]:
                failed.append(proj)
        return {
            "ok": bool(scope) and len(failed) == 0,
            "projects": results,
            "failed_projects": failed,
        }

    def bumpProject(
        self,
        project: str,
        new_version: Optional[str] = None,
        bump_part: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Atomically bump one project's intra-project targets without peers."""
        clean = self._validateProject(project)
        targets = self.resolveProjectTargets(clean)
        if not targets:
            raise FileNotFoundError(f"No version targets found for project {clean!r}")
        current_map = {
            item["path"]: self._readSingleTarget(item["path"], item["kind"])
            for item in targets
        }
        prev_ver = self.selectHighestSemver(current_map.values())
        if new_version is not None and bump_part is not None:
            raise ValueError("Pass either new_version or bump_part, not both.")
        if bump_part is not None:
            if prev_ver is None:
                raise ValueError(f"Cannot {bump_part}-bump {clean!r}: no valid SemVer.")
            target_ver = self.incrementSemver(prev_ver, part=bump_part)
        elif new_version is not None:
            cand = str(new_version).strip().lstrip("vV")
            if workspace.ProjectVersionManager.parseSemver(cand) is None:
                raise ValueError(f"Invalid semantic version: {new_version!r}")
            target_ver = cand
        else:
            raise ValueError("Provide new_version or bump_part.")
        updated: List[str] = []
        for item in targets:
            if self._writeSingleTarget(item["path"], item["kind"], target_ver):
                updated.append(item["path"])
        return {
            "ok": True,
            "project": clean,
            "previous_version": prev_ver,
            "version": target_ver,
            "updated_files": updated,
        }

    @classmethod
    def isSubstantivePath(cls, rel_path: str) -> Optional[str]:
        """Return project slug if rel_path is a substantive code/CLI/web/manifest write."""
        norm = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
        if not norm or FileAttributionLedger.is_generated_doc_path(norm):
            return None
        parts = norm.split("/")
        if len(parts) < 2:
            return None
        proj = parts[0]
        if not cls.SAFE_PROJ_RE.match(proj):
            return None
        sub = parts[1]
        if sub in ("docs", "tests") or norm == f"{proj}/project.json":
            return None
        if sub in cls.SUBSTANTIVE_SUBDIRS:
            return proj
        if len(parts) == 2 and sub in cls.SUBSTANTIVE_ROOT_FILES:
            return proj
        if sub == "data":
            if parts[-1] in cls.SUBSTANTIVE_DATA_LEAVES:
                return proj
            if len(parts) >= 3 and parts[2] == "web":
                return proj
        return None

    def classifyBumpableProjects(self, rel_paths: Sequence[str]) -> List[str]:
        """Return sorted formal project slugs with substantive writes and targets."""
        found: set[str] = set()
        for rel in rel_paths or ():
            proj = self.isSubstantivePath(rel)
            if not proj or not (self.projects_root / proj).is_dir():
                continue
            if self.resolveProjectTargets(proj):
                found.add(proj)
        return sorted(found)

    def autoBumpSprintProjects(
        self,
        sprint_id: str,
        ledger: Optional[Mapping[str, Any]] = None,
        attr_ledger: Optional[FileAttributionLedger] = None,
        rel_paths: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Auto-bump patch SemVer for impl sprint projects prior to git sealing."""
        clean_sid = str(sprint_id or "").strip()
        if not clean_sid:
            return {"ok": True, "skipped": True, "reason": "empty_sprint_id", "bumped": [], "updated_files": []}
        eff_ledger = ledger if ledger is not None else SprintStateLedger(self.paths).load_ledger(clean_sid)
        if isinstance(eff_ledger, Mapping):
            kind = str(eff_ledger.get("kind") or "impl").strip().lower()
            if kind in self.NON_IMPL_SPRINT_KINDS or bool(eff_ledger.get("data_only")):
                return {"ok": True, "skipped": True, "reason": "non_impl_sprint", "bumped": [], "updated_files": []}
        attr = attr_ledger or FileAttributionLedger(self.paths)
        existing_files = attr.load().get("files") or {}
        already = any(
            isinstance(rec, Mapping)
            and str(rec.get("sprint_id") or "").strip() == clean_sid
            and str(rec.get("writer_kind") or "").strip() == FileAttributionLedger.WRITER_SEMVER_AUTOBUMP
            for rec in existing_files.values()
        )
        if already:
            return {"ok": True, "skipped": True, "reason": "already_bumped", "bumped": [], "updated_files": []}
        attributed = list(rel_paths) if rel_paths is not None else attr.list_sprint_paths(clean_sid)
        projects = self.classifyBumpableProjects(attributed)
        if not projects:
            return {"ok": True, "skipped": True, "reason": "no_substantive_paths", "bumped": [], "updated_files": []}
        bumped: List[Dict[str, Any]] = []
        all_updated: List[str] = []
        for proj in projects:
            res = self.bumpProject(proj, bump_part="patch")
            attr.record_writes(
                res["updated_files"],
                writer_kind=FileAttributionLedger.WRITER_SEMVER_AUTOBUMP,
                sprint_id=clean_sid,
                batch_id="stage4-semver",
            )
            bumped.append(res)
            all_updated.extend(res["updated_files"])
        return {
            "ok": True,
            "skipped": False,
            "sprint_id": clean_sid,
            "bumped": bumped,
            "updated_files": all_updated,
        }

    def bumpVendorSyncedProjects(
        self,
        changed_rels: Sequence[str],
        attr_ledger: Optional[FileAttributionLedger] = None,
    ) -> Dict[str, Any]:
        """Auto-bump patch SemVer for MV3 extensions with changed vendor digests."""
        projects: set[str] = set()
        for raw_rel in changed_rels or ():
            norm = str(raw_rel or "").strip().replace("\\", "/").lstrip("/")
            if not norm or "/" not in norm:
                continue
            proj = norm.split("/", 1)[0]
            if not self.SAFE_PROJ_RE.match(proj):
                continue
            if (self.projects_root / proj / "manifest.json").is_file():
                projects.add(proj)
        if not projects:
            return {"ok": True, "bumped": [], "updated_files": []}
        attr = attr_ledger or FileAttributionLedger(self.paths)
        bumped: List[Dict[str, Any]] = []
        all_updated: List[str] = []
        for proj in sorted(projects):
            res = self.bumpProject(proj, bump_part="patch")
            attr.record_writes(
                res["updated_files"],
                writer_kind=FileAttributionLedger.WRITER_SEMVER_AUTOBUMP,
            )
            bumped.append(res)
            all_updated.extend(res["updated_files"])
        return {"ok": True, "bumped": bumped, "updated_files": all_updated}
