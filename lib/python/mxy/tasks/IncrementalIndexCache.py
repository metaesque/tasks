"""Mtime-incremental signature and section stitcher for workspace indexes."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter

from .CliReferenceGenerator import CliReferenceGenerator
from .WorkspaceInterfaceCompactor import WorkspaceInterfaceCompactor

_STAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}")
_INV_HDR_RE = re.compile(
    r"Listed Files:\s*(\d+)\s*\(([0-9.]+)([BKM])\)"
    r"(?:\s*\|\s*Collapsed Cache Dirs:\s*(\d+)\s*\((\d+)\s*files\))?"
)
_CLS_METHODS_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_$]*)\((\d+)m:([^)]+)\)")


class IncrementalIndexCache:
    """Caches per-project mtime_ns signatures and stitches workspace indexes."""

    SCHEMA_VERSION = 1
    CACHE_FILENAME = "index_mtime_cache.json"
    GENERATED_DOCS = frozenset({"INTERFACE.md", "CLI.md", "INVENTORY.md"})
    SKIP_DIRS = frozenset(
        {
            ".git",
            "__pycache__",
            "node_modules",
            ".mypy_cache",
            ".pytest_cache",
            ".ruff_cache",
            ".composer_queue",
            ".exec_queue",
            ".exec_logs",
            ".packs",
            ".partial_files",
            ".quarantine",
            ".test_runs",
            ".tokenizers",
            ".trash",
            ".gcloud_probe_ro",
            ".secrets",
            "_blobs",
            "_local_state",
            "_overlays",
            "_social_state",
            "_staging",
            "local_cas_archive",
        }
    )
    SKIP_FILES = frozenset(
        {
            ".DS_Store",
            "Thumbs.db",
            "index_mtime_cache.json",
            "sprint_queue.json",
            "pending_sprint_launch.json",
            "last_test_output.txt",
            "last_test_run.json",
            ".sync_todos_state.json",
            ".exec_auth_token",
            "WORKSPACE_INTERFACE.md",
            "WORKSPACE_CLI.md",
            "WORKSPACE_INVENTORY.md",
        }
    )

    def __init__(
        self, projects_root: Path, cache_path: Optional[Path] = None
    ) -> None:
        """Bind resolved projects_root and optional explicit JSON cache_path."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self._explicit_cache = cache_path is not None
        self.cache_path: Path = (
            Path(cache_path).expanduser().resolve()
            if cache_path is not None
            else self.projects_root / "tasks" / "data" / self.CACHE_FILENAME
        )
        self._data: Optional[Dict[str, Any]] = None
        self._dirty: bool = False

    def load(self) -> Dict[str, Any]:
        """Load persisted cache dictionary from disk or initialize empty state."""
        if self._data is not None:
            return self._data
        if self.cache_path.is_file():
            try:
                raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if (
                    isinstance(raw, dict)
                    and raw.get("schema_version") == self.SCHEMA_VERSION
                    and isinstance(raw.get("projects"), dict)
                ):
                    self._data = raw
                    return self._data
            except (OSError, ValueError):
                pass
        self._data = {
            "schema_version": self.SCHEMA_VERSION,
            "projects": {},
            "workspace": {},
        }
        return self._data

    def save(self) -> Optional[Path]:
        """Persist cache atomically when mutated and target tasks/data exists."""
        if not self._dirty or self._data is None:
            return self.cache_path if self.cache_path.is_file() else None
        todo_dir = self.projects_root / "tasks"
        if not self._explicit_cache and not (todo_dir / "data").is_dir():
            return None
        workspace.AtomicFileWriter.writeJsonAtomic(self.cache_path, self._data)
        self._dirty = False
        return self.cache_path

    @classmethod
    def _shouldSkipEntry(cls, name: str, is_dir: bool, in_docs: bool) -> bool:
        """Return True when directory or file entry is transient/generated."""
        if is_dir:
            if name in cls.SKIP_DIRS or name.startswith(".quarantine"):
                return True
            return name.startswith(".") and name != ".github"
        if name in cls.SKIP_FILES or (in_docs and name in cls.GENERATED_DOCS):
            return True
        if name.startswith(".") and name not in (".gitignore", ".Makefile.inherit"):
            return True
        if name.endswith((".bak", ".tmp", ".done", ".quarantined", ".pyc", "~")):
            return True
        return name.endswith(("_bundle.txt", "_bundle_all.txt", "_data.txt"))

    def _walkTreeStats(
        self, base_dir: Path, rel_prefix: str, in_data: bool = False, in_docs: bool = False
    ) -> List[str]:
        """Collect compact stat tokens under base_dir via fast os.scandir."""
        if not base_dir.is_dir() or base_dir.is_symlink():
            return []
        tokens: List[str] = []
        try:
            entries = sorted(os.scandir(base_dir), key=lambda e: e.name)
        except OSError:
            return []
        if in_data and len(entries) > 25:
            st = base_dir.stat()
            return [f"D:{rel_prefix}:{len(entries)}:{st.st_mtime_ns}"]
        for ent in entries:
            try:
                is_dir = ent.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if self._shouldSkipEntry(ent.name, is_dir, in_docs=in_docs):
                continue
            child_rel = f"{rel_prefix}/{ent.name}" if rel_prefix else ent.name
            if is_dir:
                tokens.extend(
                    self._walkTreeStats(
                        Path(ent.path),
                        child_rel,
                        in_data=in_data or ent.name == "data",
                        in_docs=in_docs or ent.name == "docs",
                    )
                )
            else:
                try:
                    fst = ent.stat(follow_symlinks=False)
                except OSError:
                    continue
                tokens.append(f"F:{child_rel}:{fst.st_mtime_ns}:{fst.st_size}")
        return tokens

    def computeProjectSignature(self, project_name: str) -> str:
        """Compute deterministic SHA-256 signature of project source/bin/Makefile."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            return ""
        tokens = self._walkTreeStats(proj_root, project_name)
        inh = self.projects_root / ".Makefile.inherit"
        if inh.is_file():
            ist = inh.stat()
            tokens.append(f"F:.Makefile.inherit:{ist.st_mtime_ns}:{ist.st_size}")
        if (proj_root / "lib" / "javascript" / "mxy" / "core").is_dir():
            common_tests = self.projects_root / "core" / "tests"
            tokens.extend(self._walkTreeStats(common_tests, "core/tests"))
        digest = hashlib.sha256("\n".join(tokens).encode("utf-8")).hexdigest()
        return digest[:24]

    def computeRootSignature(
        self, root_files: Sequence[str], include_config: bool = False
    ) -> str:
        """Compute deterministic signature for root governance files and config."""
        tokens: List[str] = []
        volatile = {"project_state.json", "WORKSPACE_INTERFACE.md", "WORKSPACE_CLI.md"}
        for name in root_files:
            fp = self.projects_root / name
            if not fp.is_file() or fp.is_symlink():
                continue
            st = fp.stat()
            if name in volatile:
                tokens.append(f"V:{name}:{st.st_size}")
            else:
                tokens.append(f"F:{name}:{st.st_mtime_ns}:{st.st_size}")
        if include_config:
            cfg_dir = self.projects_root / "config"
            tokens.extend(self._walkTreeStats(cfg_dir, "config"))
        return hashlib.sha256("\n".join(tokens).encode("utf-8")).hexdigest()[:24]

    def isProjectFresh(
        self, project_name: str, signature: Optional[str] = None
    ) -> bool:
        """Return True when cached signature and on-disk project docs are current."""
        proj_root = self.projects_root / project_name
        docs_dir = proj_root / "docs"
        if not all((docs_dir / d).is_file() for d in self.GENERATED_DOCS):
            return False
        sig = signature if signature is not None else self.computeProjectSignature(project_name)
        rec = self.load()["projects"].get(project_name)
        if not isinstance(rec, dict) or rec.get("sig") != sig:
            return False
        return all(isinstance(rec.get(k), str) for k in ("ws_iface", "ws_cli", "ws_inv"))

    @staticmethod
    def _extractCliSection(
        cli_gen: CliReferenceGenerator, project_name: str, zero_md: str
    ) -> str:
        """Extract one project's workspace CLI section by diffing against empty CLI."""
        zero_lns = zero_md.splitlines()
        one_lns = cli_gen.renderWorkspaceCli([project_name]).splitlines()
        norm = lambda s: _STAMP_RE.sub("<TS>", s)
        p = 0
        while p < len(zero_lns) and p < len(one_lns) and norm(zero_lns[p]) == norm(one_lns[p]):
            p += 1
        s = 0
        while (
            s < len(zero_lns) - p
            and s < len(one_lns) - p
            and norm(zero_lns[len(zero_lns) - 1 - s]) == norm(one_lns[len(one_lns) - 1 - s])
        ):
            s += 1
        end_idx = len(one_lns) - s
        if p + s < len(zero_lns):
            zero_hdrs = {ln.strip() for ln in zero_lns if ln.startswith("## ")}
            for idx in range(p, end_idx):
                if one_lns[idx].startswith("## ") and one_lns[idx].strip() not in zero_hdrs:
                    p = idx
                    break
        return "\n".join(one_lns[p:end_idx]).replace(chr(96), "").strip()

    @staticmethod
    def _parseInventoryBodyAndStats(inv_md: str) -> Tuple[str, Dict[str, int]]:
        """Split a project INVENTORY.md into its ## body and header count metrics."""
        lines = inv_md.splitlines()
        stats = {"files": 0, "bytes": 0, "cdirs": 0, "cfiles": 0}
        if len(lines) >= 2:
            m = _INV_HDR_RE.search(lines[1])
            if m:
                mult = {"B": 1, "K": 1024, "M": 1024 * 1024}.get(m.group(3), 1)
                stats["files"] = int(m.group(1))
                stats["bytes"] = int(float(m.group(2)) * mult)
                stats["cdirs"] = int(m.group(4) or 0)
                stats["cfiles"] = int(m.group(5) or 0)
        body_idx = next((i for i, ln in enumerate(lines) if ln.startswith("## ")), len(lines))
        body = "\n".join(lines[body_idx:]).replace(chr(96), "").strip()
        return body, stats

    @staticmethod
    def _compactInventoryMethods(body: str, max_methods: int = 4) -> str:
        """Compact cls:Name(8m:...) annotations down to max_methods (or 0 to strip)."""
        if max_methods <= 0:
            return _CLS_METHODS_RE.sub(r"\1", body)

        def _repl(match: re.Match[str]) -> str:
            cls_name, total_s, raw_list = match.group(1), match.group(2), match.group(3)
            total = int(total_s)
            names = [t.strip() for t in raw_list.split(",") if t.strip() and not t.strip().startswith("+")]
            kept = names[:max_methods]
            rem = max(0, total - len(kept))
            tail = f",+{rem}" if rem > 0 else ""
            return f"{cls_name}({total}m:{','.join(kept)}{tail})"

        return _CLS_METHODS_RE.sub(_repl, body)

    def syncProject(
        self, indexer: Any, project_name: str, force: bool = False
    ) -> Dict[str, Any]:
        """Refresh project docs/{INTERFACE,CLI,INVENTORY}.md only when stale."""
        proj_root = (self.projects_root / project_name).resolve()
        docs_dir = proj_root / "docs"
        sig = self.computeProjectSignature(project_name)
        if not force and self.isProjectFresh(project_name, signature=sig):
            return {
                "project": project_name,
                "skipped": True,
                "interface_path": docs_dir / "INTERFACE.md",
                "cli_path": docs_dir / "CLI.md",
                "inventory_path": docs_dir / "INVENTORY.md",
            }
        iface_path = indexer.generate_project_interface(project_name)
        cli_path = indexer.generateProjectCli(project_name)
        inv_path = indexer.generate_project_inventory(project_name)
        compactor = WorkspaceInterfaceCompactor(self.projects_root)
        ws_iface = "\n".join(compactor.render_project_section(project_name)).replace(chr(96), "").strip()
        cli_gen = CliReferenceGenerator(self.projects_root)
        zero_cli = cli_gen.renderWorkspaceCli([])
        ws_cli = self._extractCliSection(cli_gen, project_name, zero_cli)
        inv_txt = inv_path.read_text(encoding="utf-8")
        inv_body, inv_stats = self._parseInventoryBodyAndStats(inv_txt)
        ws_inv = self._compactInventoryMethods(inv_body, max_methods=4)
        self.load()["projects"][project_name] = {
            "sig": sig,
            "ws_iface": ws_iface,
            "ws_cli": ws_cli,
            "ws_inv": ws_inv,
            "inv_stats": inv_stats,
        }
        self._dirty = True
        return {
            "project": project_name,
            "skipped": False,
            "interface_path": iface_path,
            "cli_path": cli_path,
            "inventory_path": inv_path,
        }

    def stitchWorkspaceInterface(
        self, indexer: Any, project_names: Sequence[str], refresh_projects: bool = True
    ) -> str:
        """Concatenate cached compact project interface sections into WORKSPACE_INTERFACE."""
        pub_names = self._filterPublicProjects(project_names)
        data = self.load()
        ws_meta = data.setdefault("workspace", {})
        any_changed = False
        sections: List[str] = []
        compactor: Optional[WorkspaceInterfaceCompactor] = None
        for proj in pub_names:
            if not (self.projects_root / proj).is_dir():
                continue
            if refresh_projects:
                res = self.syncProject(indexer, proj)
                any_changed = any_changed or not res["skipped"]
            else:
                sig = self.computeProjectSignature(proj)
                rec = data["projects"].get(proj)
                if not isinstance(rec, dict) or rec.get("sig") != sig or "ws_iface" not in rec:
                    compactor = compactor or WorkspaceInterfaceCompactor(self.projects_root)
                    sec = "\n".join(compactor.render_project_section(proj)).replace(chr(96), "").strip()
                    rec = dict(rec) if isinstance(rec, dict) else {}
                    rec.update({"sig": sig, "ws_iface": sec})
                    data["projects"][proj] = rec
                    self._dirty = True
                    any_changed = True
            sec_txt = str(data["projects"][proj].get("ws_iface") or "").strip()
            if sec_txt:
                sections.append(sec_txt)
        header = str(ws_meta.get("iface_header") or "").strip()
        if any_changed or not header or ws_meta.get("iface_projects") != list(pub_names):
            compactor = compactor or WorkspaceInterfaceCompactor(self.projects_root)
            header = compactor.render_workspace_interface([]).replace(chr(96), "").strip()
            if "Legend (" not in header:
                stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                header = "\n".join(compactor.build_legend_lines(stamp)).replace(chr(96), "").strip()
            ws_meta["iface_header"] = header
            ws_meta["iface_projects"] = list(pub_names)
            self._dirty = True
        blocks = [b for b in (header, *sections) if b]
        return "\n\n".join(blocks).rstrip() + "\n"

    def stitchWorkspaceCli(
        self, indexer: Any, project_names: Sequence[str], refresh_projects: bool = True
    ) -> str:
        """Concatenate cached CLI sections into WORKSPACE_CLI (<35 KB guarded)."""
        pub_names = self._filterPublicProjects(project_names)
        data = self.load()
        ws_meta = data.setdefault("workspace", {})
        root_sig = self.computeRootSignature(("Makefile", ".Makefile.inherit"))
        any_changed = ws_meta.get("cli_root_sig") != root_sig
        cli_gen: Optional[CliReferenceGenerator] = None
        zero_cli: Optional[str] = None
        sections: List[str] = []
        for proj in pub_names:
            if not (self.projects_root / proj).is_dir():
                continue
            if refresh_projects:
                res = self.syncProject(indexer, proj)
                any_changed = any_changed or not res["skipped"]
            else:
                sig = self.computeProjectSignature(proj)
                rec = data["projects"].get(proj)
                if not isinstance(rec, dict) or rec.get("sig") != sig or "ws_cli" not in rec:
                    cli_gen = cli_gen or CliReferenceGenerator(self.projects_root)
                    zero_cli = zero_cli if zero_cli is not None else cli_gen.renderWorkspaceCli([])
                    sec = self._extractCliSection(cli_gen, proj, zero_cli)
                    rec = dict(rec) if isinstance(rec, dict) else {}
                    rec.update({"sig": sig, "ws_cli": sec})
                    data["projects"][proj] = rec
                    self._dirty = True
                    any_changed = True
            sec_txt = str(data["projects"][proj].get("ws_cli") or "").strip()
            if sec_txt:
                sections.append(sec_txt)
        if (
            not any_changed
            and ws_meta.get("cli_projects") == list(pub_names)
            and isinstance(ws_meta.get("cli_full"), str)
        ):
            return str(ws_meta["cli_full"])
        cli_gen = cli_gen or CliReferenceGenerator(self.projects_root)
        header = str(ws_meta.get("cli_header") or "").strip()
        if any_changed or not header:
            zero_cli = zero_cli if zero_cli is not None else cli_gen.renderWorkspaceCli([])
            header = zero_cli.replace(chr(96), "").strip()
            ws_meta["cli_header"] = header
        stitched = "\n\n".join(b for b in (header, *sections) if b).rstrip() + "\n"
        if len(stitched.encode("utf-8")) > 34 * 1024 or "Projects (0)" in header:
            stitched = cli_gen.renderWorkspaceCli(list(pub_names)).replace(chr(96), "")
        ws_meta["cli_root_sig"] = root_sig
        ws_meta["cli_projects"] = list(pub_names)
        ws_meta["cli_full"] = stitched
        self._dirty = True
        return stitched

    def _filterPublicProjects(self, project_names: Sequence[str]) -> List[str]:
        """Exclude private config/local/repos.json directories from root indexes."""
        local_doc = workspace.RepoManifest(
            projects_root=self.projects_root
        ).loadLocal()
        priv_dirs = {
            val
            for item in local_doc["repos"]
            for val in (item["dir"], item["target_dir"])
            if val and val != "."
        }
        return [proj for proj in project_names if proj not in priv_dirs]

    def stitchWorkspaceInventory(
        self, indexer: Any, project_names: Sequence[str], refresh_projects: bool = True
    ) -> str:
        """Concatenate cached root/config and project inventories into WORKSPACE_INVENTORY."""
        from .WorkspaceTreeScanner import WorkspaceTreeScanner

        pub_names = self._filterPublicProjects(project_names)
        data = self.load()
        ws_meta = data.setdefault("workspace", {})
        root_files = getattr(indexer, "ROOT_GOVERNANCE_FILES", ())
        root_sig = self.computeRootSignature(root_files, include_config=True)
        if ws_meta.get("inv_root_sig") != root_sig or "inv_root_sec" not in ws_meta:
            focus = [
                g for g in root_files
                if (self.projects_root / g).is_file() and not (self.projects_root / g).is_symlink()
            ]
            cfg = self.projects_root / "config"
            if cfg.is_dir() and not cfg.is_symlink():
                focus.append("config")
            if focus:
                raw_root = WorkspaceTreeScanner().scan(
                    self.projects_root, focus_subdirs=focus, scope_label="ROOT"
                )
                enr_root = indexer._enrich_inventory_markdown(raw_root, max_methods=4)
                r_body, r_stats = self._parseInventoryBodyAndStats(enr_root)
            else:
                r_body, r_stats = "", {"files": 0, "bytes": 0, "cdirs": 0, "cfiles": 0}
            ws_meta.update({"inv_root_sig": root_sig, "inv_root_sec": r_body, "inv_root_stats": r_stats})
            self._dirty = True
        tot = dict(ws_meta.get("inv_root_stats") or {"files": 0, "bytes": 0, "cdirs": 0, "cfiles": 0})
        sections = [str(ws_meta.get("inv_root_sec") or "").strip()]
        for proj in pub_names:
            p_dir = self.projects_root / proj
            if proj == "config" or not p_dir.is_dir() or p_dir.is_symlink():
                continue
            if refresh_projects:
                self.syncProject(indexer, proj)
            else:
                sig = self.computeProjectSignature(proj)
                rec = data["projects"].get(proj)
                if not isinstance(rec, dict) or rec.get("sig") != sig or "ws_inv" not in rec:
                    inv_p = indexer.generate_project_inventory(proj)
                    body, st = self._parseInventoryBodyAndStats(inv_p.read_text(encoding="utf-8"))
                    rec = dict(rec) if isinstance(rec, dict) else {}
                    rec.update({"sig": sig, "ws_inv": self._compactInventoryMethods(body, 4), "inv_stats": st})
                    data["projects"][proj] = rec
                    self._dirty = True
            p_rec = data["projects"][proj]
            p_st = p_rec.get("inv_stats") or {}
            for k in ("files", "bytes", "cdirs", "cfiles"):
                tot[k] = int(tot.get(k, 0)) + int(p_st.get(k, 0))
            sec_txt = str(p_rec.get("ws_inv") or "").strip()
            if sec_txt:
                sections.append(sec_txt)
        fmt_b = WorkspaceTreeScanner.format_compact_bytes(int(tot.get("bytes", 0)))
        c_tail = (
            f" | Collapsed Cache Dirs: {tot['cdirs']} ({tot['cfiles']} files)"
            if int(tot.get("cdirs", 0)) > 0
            else ""
        )
        root_lbl = self.projects_root.name or "workspace"
        hdr = (
            f"# WORKSPACE INVENTORY: {root_lbl}\n"
            f"Scope: ALL | Listed Files: {tot.get('files', 0)} ({fmt_b}){c_tail}"
        ).replace(chr(96), "")
        body_joined = "\n\n".join(s for s in sections if s)
        out = f"{hdr}\n\n{body_joined}\n" if body_joined else f"{hdr}\n"
        if len(out.encode("utf-8")) > 49 * 1024:
            out = self._compactInventoryMethods(out, max_methods=0)
        return out

    def syncWorkspaceIndexes(
        self,
        indexer: Any,
        project_names: Optional[Sequence[str]] = None,
        on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Dict[str, Any]:
        """Incrementally sync all project docs and stitch workspace indexes."""
        names = (
            list(project_names)
            if project_names is not None
            else indexer.discover_formal_projects()
        )
        project_results: List[Dict[str, Any]] = []
        skipped: List[str] = []
        refreshed: List[str] = []
        for proj in names:
            if not (self.projects_root / proj).is_dir():
                continue
            res = self.syncProject(indexer, proj)
            project_results.append(res)
            (skipped if res["skipped"] else refreshed).append(proj)
            if on_project_done is not None:
                on_project_done(res)
        ws_iface = indexer._write_if_changed(
            self.projects_root / indexer.WORKSPACE_INTERFACE_FILENAME,
            self.stitchWorkspaceInterface(indexer, names, refresh_projects=False),
        )
        ws_cli = indexer._write_if_changed(
            self.projects_root / indexer.WORKSPACE_CLI_FILENAME,
            self.stitchWorkspaceCli(indexer, names, refresh_projects=False),
        )
        ws_inv = indexer._write_if_changed(
            self.projects_root / indexer.WORKSPACE_INVENTORY_FILENAME,
            self.stitchWorkspaceInventory(indexer, names, refresh_projects=False),
        )
        self.save()
        return {
            "projects": project_results,
            "refreshed_projects": refreshed,
            "skipped_projects": skipped,
            "workspace_interface": ws_iface,
            "workspace_cli": ws_cli,
            "workspace_inventory": ws_inv,
        }
