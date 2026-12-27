"""Fast O(Projects) concatenating stitcher for root WORKSPACE_* Markdown docs."""

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence


class WorkspaceDocStitcher:
    """Stitches root WORKSPACE_INTERFACE.md and WORKSPACE_INVENTORY.md in O(Projects)."""

    WORKSPACE_INTERFACE_FILENAME = "WORKSPACE_INTERFACE.md"
    WORKSPACE_INVENTORY_FILENAME = "WORKSPACE_INVENTORY.md"
    WORKSPACE_CLI_FILENAME = "WORKSPACE_CLI.md"
    FORMAL_PROJECT_DIRS = ("bin", "data", "docs", "lib", "tests")
    ROOT_GOVERNANCE_FILES = (
        "AGENTS.md",
        "Makefile",
        ".Makefile.inherit",
        ".gitignore",
        "Dockerfile",
        "project_state.json",
        "WORKSPACE_INTERFACE.md",
        "WORKSPACE_CLI.md",
    )
    _HASH_TOKEN_RE = re.compile(r"\b(?:sha256|md5):[0-9a-f]{8,64}\b", re.IGNORECASE)
    _LISTED_FILES_RE = re.compile(r"\bListed Files:\s*([0-9,]+)")

    def __init__(self, projects_root: Path | str) -> None:
        """Anchor stitcher at resolved PROJECTS_ROOT without Path.cwd()."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()

    def discoverFormalProjects(self) -> List[str]:
        """Return sorted formal sibling project directories under projects_root."""
        if not self.projects_root.is_dir():
            return []
        found: List[str] = []
        for child in sorted(self.projects_root.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            if all((child / req).is_dir() for req in self.FORMAL_PROJECT_DIRS):
                found.append(child.name)
        return found

    def _filterPublicProjects(self, project_names: Sequence[str]) -> List[str]:
        """Exclude private config/local/repos.json directories from root routers."""
        from .IncrementalIndexCache import IncrementalIndexCache

        return IncrementalIndexCache(self.projects_root)._filterPublicProjects(
            project_names
        )

    @classmethod
    def sanitizeMarkdown(cls, raw_text: str) -> str:
        """Normalize LF endings and strip inline backticks and hash tokens."""
        norm = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        cleaned = cls._HASH_TOKEN_RE.sub("", norm.replace("`", ""))
        return cleaned

    @staticmethod
    def formatCompactBytes(num_bytes: int) -> str:
        """Format a byte count concisely as B, K, or M."""
        size = max(0, int(num_bytes))
        if size >= 1024 * 1024:
            return f"{size / (1024 * 1024):.1f}M"
        if size >= 1024:
            return f"{size / 1024:.1f}K"
        return f"{size}B"

    @staticmethod
    def writeIfChanged(out_path: Path, content: str) -> Path:
        """Write UTF-8 LF text atomically only when absent or changed on disk."""
        norm = content.replace("\r\n", "\n").replace("\r", "\n")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.is_file():
            try:
                existing = out_path.read_text(encoding="utf-8", errors="replace")
                if existing.replace("\r\n", "\n") == norm:
                    return out_path
            except OSError:
                pass
        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=str(out_path.parent),
                prefix=f".{out_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                fh.write(norm)
                fh.flush()
                tmp_path = Path(fh.name)
            os.replace(tmp_path, out_path)
            tmp_path = None
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return out_path

    def readProjectDoc(
        self,
        project_name: str,
        doc_filename: str,
    ) -> Optional[Dict[str, Any]]:
        """Read one persisted <project>/docs/<doc_filename> with zero source parsing."""
        doc_path = self.projects_root / project_name / "docs" / doc_filename
        if not doc_path.is_file():
            return None
        raw = doc_path.read_text(encoding="utf-8", errors="replace")
        clean = self.sanitizeMarkdown(raw)
        lines = clean.splitlines()
        listed_files = 0
        for ln in lines[:6]:
            match = self._LISTED_FILES_RE.search(ln)
            if match:
                listed_files = int(match.group(1).replace(",", ""))
                break
        return {
            "project": project_name,
            "rel_path": f"{project_name}/docs/{doc_filename}",
            "text": clean,
            "lines": len(lines),
            "bytes": len(clean.encode("utf-8")),
            "listed_files": listed_files,
        }

    @staticmethod
    def _stripInterfacePreamble(text: str) -> str:
        """Strip redundant per-project H1 and auto-generated preamble lines."""
        lines = text.splitlines()
        idx = 0
        if idx < len(lines) and lines[idx].startswith("# "):
            idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        if idx < len(lines) and lines[idx].startswith("Auto-generated on "):
            idx += 1
            if idx < len(lines) and lines[idx].startswith("so AI collaborators"):
                idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        body: List[str] = []
        for ln in lines[idx:]:
            if ln.startswith("# "):
                body.append("### " + ln[2:].strip())
            else:
                body.append(ln)
        return "\n".join(body).strip()

    @staticmethod
    def _stripInventoryPreamble(text: str) -> str:
        """Strip redundant per-project WORKSPACE INVENTORY H1 and Scope lines."""
        lines = text.splitlines()
        idx = 0
        if idx < len(lines) and lines[idx].startswith("# "):
            idx += 1
        if idx < len(lines) and lines[idx].startswith("Scope:"):
            idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        return "\n".join(lines[idx:]).strip()

    def _collectRootGovernanceEntries(self) -> List[Dict[str, Any]]:
        """Collect stat-only metadata for existing root governance files."""
        entries: List[Dict[str, Any]] = []
        for name in self.ROOT_GOVERNANCE_FILES:
            fp = self.projects_root / name
            if fp.is_file() and not fp.is_symlink():
                try:
                    size = int(fp.stat().st_size)
                except OSError:
                    continue
                entries.append({"name": name, "bytes": size})
        return entries

    def renderWorkspaceInterface(
        self,
        project_names: Optional[Sequence[str]] = None,
    ) -> str:
        """Concatenate existing <project>/docs/INTERFACE.md files with deterministic TOC."""
        raw_names = (
            list(project_names)
            if project_names is not None
            else self.discoverFormalProjects()
        )
        names = self._filterPublicProjects(raw_names)
        docs = [self.readProjectDoc(proj, "INTERFACE.md") for proj in names]
        out: List[str] = [
            "# Workspace Interface Index",
            "",
            "Auto-generated O(Projects) router stitched from per-project docs/INTERFACE.md.",
            "Legend: Table of Contents lists every formal project and source index path.",
            "Legend: Each Project banner concatenates persisted docs/INTERFACE.md verbatim.",
            "Legend: Read-only synced common copies remain owned by common/; zero hashes.",
            "",
            "## Table of Contents",
            "",
        ]
        for proj, doc in zip(names, docs):
            if doc is None:
                out.append(f"- {proj}: {proj}/docs/INTERFACE.md (missing)")
            else:
                size_s = self.formatCompactBytes(doc["bytes"])
                out.append(
                    f"- {proj}: {doc['rel_path']} ({doc['lines']} lines, {size_s})"
                )
        for proj, doc in zip(names, docs):
            out.extend(
                [
                    "",
                    "---",
                    "",
                    f"## Project: {proj}",
                    "",
                    f"Source: {proj}/docs/INTERFACE.md",
                    "",
                ]
            )
            if doc is None:
                out.append(
                    f"- Missing persisted {proj}/docs/INTERFACE.md; run make -C {proj} index."
                )
            else:
                body = self._stripInterfacePreamble(doc["text"])
                out.append(body if body else f"- Empty {proj}/docs/INTERFACE.md.")
        return "\n".join(out).rstrip() + "\n"

    def stitchWorkspaceInterface(
        self,
        project_names: Optional[Sequence[str]] = None,
    ) -> Path:
        """Assemble and atomically write root WORKSPACE_INTERFACE.md."""
        rendered = self.renderWorkspaceInterface(project_names)
        return self.writeIfChanged(
            self.projects_root / self.WORKSPACE_INTERFACE_FILENAME,
            rendered,
        )

    def renderWorkspaceInventory(
        self,
        project_names: Optional[Sequence[str]] = None,
    ) -> str:
        """Concatenate existing <project>/docs/INVENTORY.md files with deterministic TOC."""
        raw_names = (
            list(project_names)
            if project_names is not None
            else self.discoverFormalProjects()
        )
        names = self._filterPublicProjects(raw_names)
        docs = [self.readProjectDoc(proj, "INVENTORY.md") for proj in names]
        root_files = self._collectRootGovernanceEntries()
        total_listed = len(root_files) + sum(
            doc["listed_files"] for doc in docs if doc is not None
        )
        root_lbl = (self.projects_root.name or "workspace").replace("`", "")
        out: List[str] = [
            f"# WORKSPACE INVENTORY: {root_lbl}",
            f"Scope: ALL | Projects: {len(names)} | Listed Files: {total_listed}",
            "",
            "## Table of Contents",
            "",
            f"- root: Root governance files ({len(root_files)} files)",
        ]
        for proj, doc in zip(names, docs):
            if doc is None:
                out.append(f"- {proj}: {proj}/docs/INVENTORY.md (missing)")
            else:
                size_s = self.formatCompactBytes(doc["bytes"])
                out.append(
                    f"- {proj}: {doc['rel_path']} ({doc['listed_files']} files, {size_s})"
                )
        if root_files:
            root_total_b = sum(item["bytes"] for item in root_files)
            out.extend(
                [
                    "",
                    "---",
                    "",
                    f"## / ({len(root_files)} files, {self.formatCompactBytes(root_total_b)})",
                ]
            )
            for item in root_files:
                out.append(
                    f"- {item['name']} | {self.formatCompactBytes(item['bytes'])}"
                )
        for proj, doc in zip(names, docs):
            out.extend(
                [
                    "",
                    "---",
                    "",
                    f"## Project: {proj}",
                    "",
                    f"Source: {proj}/docs/INVENTORY.md",
                    "",
                ]
            )
            if doc is None:
                out.append(
                    f"- Missing persisted {proj}/docs/INVENTORY.md; run make -C {proj} index."
                )
            else:
                body = self._stripInventoryPreamble(doc["text"])
                out.append(body if body else f"- Empty {proj}/docs/INVENTORY.md.")
        return "\n".join(out).rstrip() + "\n"

    def stitchWorkspaceInventory(
        self,
        project_names: Optional[Sequence[str]] = None,
    ) -> Path:
        """Assemble and atomically write root WORKSPACE_INVENTORY.md."""
        rendered = self.renderWorkspaceInventory(project_names)
        return self.writeIfChanged(
            self.projects_root / self.WORKSPACE_INVENTORY_FILENAME,
            rendered,
        )

    def refreshAndStitch(
        self,
        targets: Optional[Sequence[str]] = None,
        force: bool = False,
        all_formal: bool = False,
        indexer: Optional[Any] = None,
        cache: Optional[Any] = None,
        on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Dict[str, Any]:
        """Refresh target docs and stitch root WORKSPACE_{INTERFACE,CLI,INVENTORY}.md."""
        from .IncrementalIndexCache import IncrementalIndexCache
        from .InterfaceGenerator import InterfaceGenerator

        eff_indexer = indexer if indexer is not None else InterfaceGenerator(self.projects_root)
        eff_cache = cache if cache is not None else IncrementalIndexCache(self.projects_root)
        formal = self.discoverFormalProjects()
        if all_formal or targets is None:
            sync_targets = list(formal if targets is None else targets)
        else:
            sync_targets = list(targets)

        project_results: List[Dict[str, Any]] = []
        for proj in sync_targets:
            if not (self.projects_root / proj).is_dir():
                continue
            item = eff_cache.syncProject(eff_indexer, proj, force=bool(force))
            project_results.append(item)
            if on_project_done is not None:
                on_project_done(item)

        pub_formal = eff_cache._filterPublicProjects(formal)
        ws_iface = self.stitchWorkspaceInterface(pub_formal)
        ws_cli = self.writeIfChanged(
            self.projects_root / self.WORKSPACE_CLI_FILENAME,
            eff_cache.stitchWorkspaceCli(eff_indexer, pub_formal, refresh_projects=False),
        )
        ws_inv = self.stitchWorkspaceInventory(pub_formal)
        eff_cache.save()
        return {
            "projects": project_results,
            "workspace_interface": ws_iface,
            "workspace_cli": ws_cli,
            "workspace_inventory": ws_inv,
        }
