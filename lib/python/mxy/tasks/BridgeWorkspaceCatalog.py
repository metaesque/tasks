"""Workspace file catalog, bundle freshness manager, SHA-12 cache, and prompt loader."""

import datetime
import hashlib
import json
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core.workspace.PromptLoader import PromptLoader  # noqa: E402
from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402
from mxy.tasks.ProjectBundler import ProjectBundler  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceTreeScanner import WorkspaceTreeScanner  # noqa: E402


class BridgeWorkspaceCatalog:
    """Manages workspace file enumeration, bundle freshness, SHA-12 caches, and prompt registries."""

    MAX_READ_FILE_BYTES = 16 * 1024 * 1024
    DOWNLOADS_PACK_MAX_AGE_DAYS = 30.0
    MAX_DOWNLOADS_PACKS = 25
    NON_STALE_TRIGGER_DOC_NAMES: Set[str] = {"INTERFACE.md", "INVENTORY.md"}
    BUNDLE_MANIFEST_ROW_RE = re.compile(
        r"^\s*-\s+(?P<rel>\S+)\s+\|\s+(?P<lines>[\d,]+)\s+lines\s+\|\s+"
        r"(?P<bytes>[\d,]+)\s+B\s+\|\s+sha256:(?P<sha>[0-9a-f]{12})\s*$",
        re.MULTILINE,
    )

    _BUNDLE_LOCK = threading.Lock()
    _CACHE_LOCK = threading.Lock()
    _SHA_CACHE: Dict[str, Tuple[int, int, str]] = {}
    _MANIFEST_CACHE: Dict[str, Tuple[int, int, List[Dict[str, Any]]]] = {}

    @classmethod
    def _resolve_state_seams(
        cls,
        bridge_cls: Any = None,
        bundle_lock: Optional[threading.Lock] = None,
        cache_lock: Optional[threading.Lock] = None,
    ) -> Tuple[
        threading.Lock,
        threading.Lock,
        Dict[str, Tuple[int, int, str]],
        Dict[str, Tuple[int, int, List[Dict[str, Any]]]],
        int,
    ]:
        """Resolve lock, cache, and byte-ceiling seams across BridgeWorkspaceCatalog and HodoBridgeHandler."""
        b_lock = bundle_lock or getattr(bridge_cls, "_BUNDLE_LOCK", None) or cls._BUNDLE_LOCK
        c_lock = cache_lock or getattr(bridge_cls, "_CACHE_LOCK", None) or cls._CACHE_LOCK
        sha_cache = getattr(bridge_cls, "_SHA_CACHE", None)
        if not isinstance(sha_cache, dict):
            sha_cache = cls._SHA_CACHE
        man_cache = getattr(bridge_cls, "_MANIFEST_CACHE", None)
        if not isinstance(man_cache, dict):
            man_cache = cls._MANIFEST_CACHE
        max_bytes = int(getattr(bridge_cls, "MAX_READ_FILE_BYTES", cls.MAX_READ_FILE_BYTES))
        return b_lock, c_lock, sha_cache, man_cache, max_bytes

    @staticmethod
    def compute_sha12_text(text: str) -> str:
        """Compute 12-char lowercase hex SHA-256 matching ProjectBundler manifest digests."""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[: 12]

    @classmethod
    def cached_file_sha12(
        cls,
        abs_path: Path,
        bridge_cls: Any = None,
        cache_lock: Optional[threading.Lock] = None,
    ) -> Optional[str]:
        """Return 12-char SHA-256 digest cached by (st_mtime_ns, st_size)."""
        _b_lock, c_lock, sha_cache, _man_cache, max_bytes = cls._resolve_state_seams(
            bridge_cls=bridge_cls, cache_lock=cache_lock
        )
        try:
            st = abs_path.stat()
            if st.st_size > max_bytes:
                return None
            key = str(abs_path.resolve())
            with c_lock:
                cached = sha_cache.get(key)
                if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                    return cached[2]
            raw_text = abs_path.read_text(encoding="utf-8", errors="replace")
            sha12 = cls.compute_sha12_text(raw_text)
            with c_lock:
                sha_cache[key] = (st.st_mtime_ns, st.st_size, sha12)
            return sha12
        except OSError:
            return None

    @classmethod
    def parse_bundle_manifest_entries(
        cls,
        raw_text: str,
        paths: Optional[WorkspacePaths] = None,
        bridge_cls: Any = None,
    ) -> List[Dict[str, Any]]:
        """Extract constituent file entries from a METACLAW bundle or pack header."""
        if not raw_text.lstrip().startswith("# METACLAW "):
            return []
        sep_idx = raw_text.find("\n" + ("=" * 88))
        header_slice = raw_text[: sep_idx if sep_idx != -1 else 262144]
        entries: List[Dict[str, Any]] = []
        for match in cls.BUNDLE_MANIFEST_ROW_RE.finditer(header_slice):
            rel_p = match.group("rel").strip()
            n_lines = int(match.group("lines").replace(",", ""))
            n_bytes = int(match.group("bytes").replace(",", ""))
            sha12 = match.group("sha").lower()
            live_sha: Optional[str] = None
            if paths is not None:
                cand_abs = (paths.projects_root / rel_p).resolve()
                try:
                    cand_abs.relative_to(paths.projects_root)
                    if cand_abs.is_file():
                        live_sha = cls.cached_file_sha12(cand_abs, bridge_cls=bridge_cls)
                except ValueError:
                    live_sha = None
            entries.append(
                {
                    "rel_path": rel_p,
                    "lines": n_lines,
                    "bytes": n_bytes,
                    "sha256_12": sha12,
                    "live_disk_sha12": live_sha,
                }
            )
        return entries

    @classmethod
    def load_canonical_prompts(cls, paths: WorkspacePaths) -> Dict[str, Any]:
        """Load canonical config/prompts/*.md templates via shared PromptLoader."""
        loader = PromptLoader(
            projects_root=paths.projects_root, prompts_dir=paths.prompts_dir
        )
        return loader.load_all_prompts()

    @classmethod
    def load_prompt_registry_response(
        cls,
        paths: WorkspacePaths,
        query_params: Optional[Dict[str, List[str]]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Load ProjectPromptRegistry snapshot for GET /prompt-registry."""
        from mxy.core.workspace.ProjectPromptRegistry import ProjectPromptRegistry

        qs = query_params or {}
        raw_profile = ((qs.get("profile") or [None])[0] or "").strip() or None
        raw_projs = qs.get("projects") or qs.get("project") or []
        proj_list: Optional[List[str]] = None
        if raw_projs:
            proj_list = [
                tok.strip()
                for entry in raw_projs
                for tok in str(entry or "").split(",")
                if tok.strip()
            ]
        try:
            reg = ProjectPromptRegistry(projects_root=paths.projects_root)
            return 200, reg.load_registry(profile_id=raw_profile, project_names=proj_list)
        except (ValueError, FileNotFoundError) as exc:
            return 400, {"ok": False, "error": str(exc)}

    @classmethod
    def _rebuild_single_project_bundles(
        cls,
        proj: str,
        p_root: Path,
        bundler: ProjectBundler,
        indexer: InterfaceGenerator,
    ) -> bool:
        """Rebuild stale code or data bundles for a single project and return True when rebuilt."""
        rebuilt_proj = False
        slim_path = p_root / f"{proj}{ProjectBundler.BUNDLE_SUFFIX}"
        all_path = p_root / f"{proj}{ProjectBundler.BUNDLE_ALL_SUFFIX}"
        data_path = p_root / f"{proj}{ProjectBundler.DATA_BUNDLE_SUFFIX}"
        inv_path = p_root / "docs" / "INVENTORY.md"

        if (p_root / "docs").is_dir() and not inv_path.is_file():
            try:
                indexer.generate_project_inventory(proj)
            except OSError:
                pass

        all_sources = bundler.collect_project_files(proj, include_tests=True)
        non_iface_sources = [
            p for p in all_sources if p.name not in cls.NON_STALE_TRIGGER_DOC_NAMES
        ]
        if non_iface_sources:
            slim_sources = [
                p
                for p in bundler.collect_project_files(proj, include_tests=False)
                if p.name not in cls.NON_STALE_TRIGGER_DOC_NAMES
            ]
            has_existing_bundle = slim_path.is_file() or all_path.is_file()
            has_code_tree = any(
                len(p.relative_to(p_root).parts) >= 2
                and p.relative_to(p_root).parts[0] in ("bin", "lib", "ext", "tests")
                for p in non_iface_sources
            )
            if has_existing_bundle or has_code_tree:
                try:
                    slim_mtime = slim_path.stat().st_mtime if slim_path.is_file() else 0.0
                    all_mtime = all_path.stat().st_mtime if all_path.is_file() else 0.0
                    latest_slim_src = max((f.stat().st_mtime for f in slim_sources), default=0.0)
                    latest_all_src = max(
                        (f.stat().st_mtime for f in non_iface_sources), default=0.0
                    )
                    slim_stale = (not slim_path.is_file()) or (latest_slim_src > slim_mtime + 1e-6)
                    all_stale = (not all_path.is_file()) or (latest_all_src > all_mtime + 1e-6)
                    if slim_stale or all_stale:
                        indexer.generate_project_inventory(proj)
                        bundler.bundle_project_pair(proj)
                        rebuilt_proj = True
                except OSError:
                    pass

        data_sources = bundler.collect_project_data_files(proj)
        if data_sources:
            try:
                data_mtime = data_path.stat().st_mtime if data_path.is_file() else 0.0
                latest_data_src = max((f.stat().st_mtime for f in data_sources), default=0.0)
                if (not data_path.is_file()) or (latest_data_src > data_mtime + 1e-6):
                    bundler.bundle_project_data(proj)
                    rebuilt_proj = True
            except OSError:
                pass
        elif data_path.is_file():
            data_path.unlink(missing_ok=True)

        return rebuilt_proj

    @staticmethod
    def _public_projects(
        paths: WorkspacePaths, project_names: Sequence[str]
    ) -> List[str]:
        """Exclude private config/local/repos.json directories from root routers."""
        from .IncrementalIndexCache import IncrementalIndexCache

        return IncrementalIndexCache(paths.projects_root)._filterPublicProjects(
            project_names
        )

    @classmethod
    def ensure_fresh_project_bundles(
        cls,
        paths: WorkspacePaths,
        project_names: Optional[Iterable[str]] = None,
        refresh_workspace_inventory: bool = True,
        bridge_cls: Any = None,
        bundle_lock: Optional[threading.Lock] = None,
    ) -> List[str]:
        """Auto-rebuild stale project bundles and ensure persisted project/workspace inventories."""
        b_lock, _c_lock, _sha_cache, _man_cache, _max_bytes = cls._resolve_state_seams(
            bridge_cls=bridge_cls, bundle_lock=bundle_lock
        )
        rebuilt: List[str] = []
        with b_lock:
            bundler = ProjectBundler(paths.projects_root)
            indexer = InterfaceGenerator(paths.projects_root)
            formal_projects = WorkspacePaths.discover_formal_projects(paths.projects_root)
            candidates = list(project_names) if project_names is not None else formal_projects

            for proj in candidates:
                p_root = paths.projects_root / proj
                if not p_root.is_dir():
                    continue
                if cls._rebuild_single_project_bundles(proj, p_root, bundler, indexer):
                    if proj not in rebuilt:
                        rebuilt.append(proj)

            if (
                refresh_workspace_inventory
                and (rebuilt or not paths.workspace_inventory_path.is_file())
                and formal_projects
            ):
                try:
                    pub = cls._public_projects(paths, formal_projects)
                    indexer.generate_workspace_inventory(project_names=pub)
                except OSError:
                    pass

        return rebuilt

    @classmethod
    def stitch_workspace_interface(
        cls,
        paths: WorkspacePaths,
        indexer: Optional[InterfaceGenerator] = None,
    ) -> Path:
        """Render slim model-agnostic WORKSPACE_INTERFACE.md without regenerating per-project files."""
        eff_indexer = indexer or InterfaceGenerator(paths.projects_root)
        pub = cls._public_projects(paths, eff_indexer.discover_formal_projects())
        return eff_indexer.generate_workspace_interface(
            project_names=pub, refresh_project_interfaces=False
        )

    @staticmethod
    def _extract_inventory_sections(md_text: str) -> Tuple[int, int, int, str]:
        """Extract listed-file counts, collapsed-cache counts, and body sections from INVENTORY.md."""
        listed_f = 0
        collapsed_d = 0
        collapsed_f = 0
        lines = md_text.splitlines()
        body_start = len(lines)
        for idx, ln in enumerate(lines):
            if ln.startswith("Scope: "):
                m_lf = re.search(r"Listed Files:\s*(\d+)", ln)
                if m_lf:
                    listed_f = int(m_lf.group(1))
                m_cd = re.search(r"Collapsed Cache Dirs:\s*(\d+)\s*\((\d+)\s*files\)", ln)
                if m_cd:
                    collapsed_d = int(m_cd.group(1))
                    collapsed_f = int(m_cd.group(2))
            if ln.startswith("## "):
                body_start = idx
                break
        sec_txt = "\n".join(lines[body_start :]).strip()
        return listed_f, collapsed_d, collapsed_f, sec_txt

    @classmethod
    def stitch_workspace_inventory(
        cls,
        paths: WorkspacePaths,
        indexer: Optional[InterfaceGenerator] = None,
    ) -> Path:
        """Assemble WORKSPACE_INVENTORY.md reusing persisted INVENTORY.md on untouched projects."""
        eff_indexer = indexer or InterfaceGenerator(paths.projects_root)
        formal = cls._public_projects(paths, eff_indexer.discover_formal_projects())
        scanner = WorkspaceTreeScanner()

        root_targets: List[str] = []
        for gov_name in InterfaceGenerator.ROOT_GOVERNANCE_FILES:
            gov_p = paths.projects_root / gov_name
            if gov_p.is_file() and not gov_p.is_symlink():
                root_targets.append(gov_name)
        cfg_dir = paths.projects_root / "config"
        if cfg_dir.is_dir() and not cfg_dir.is_symlink():
            root_targets.append("config")

        head_scan = scanner.scan(
            paths.projects_root,
            focus_subdirs=root_targets,
            scope_label="ALL",
        )
        tot_files, tot_col_d, tot_col_f, root_sec = cls._extract_inventory_sections(head_scan)
        section_blocks: List[str] = [root_sec] if root_sec else []

        for proj in formal:
            p_dir = paths.projects_root / proj
            if not p_dir.is_dir():
                continue
            inv_p = p_dir / "docs" / "INVENTORY.md"
            if not inv_p.is_file():
                inv_p = eff_indexer.generate_project_inventory(proj)
            p_txt = inv_p.read_text(encoding="utf-8", errors="replace")
            pf, pcd, pcf, p_sec = cls._extract_inventory_sections(p_txt)
            tot_files += pf
            tot_col_d += pcd
            tot_col_f += pcf
            if p_sec:
                section_blocks.append(p_sec)

        col_note = (
            f" | Collapsed Cache Dirs: {tot_col_d} ({tot_col_f} files)"
            if tot_col_d > 0
            else ""
        )
        clean_root = (paths.projects_root.name or "workspace").replace("`", "")
        out_lines = [
            f"# WORKSPACE INVENTORY: {clean_root}",
            f"Scope: ALL | Listed Files: {tot_files}{col_note}",
            "",
        ]
        if section_blocks:
            out_lines.append("\n\n".join(section_blocks))
        rendered = "\n".join(out_lines).replace("`", "").rstrip() + "\n"
        return eff_indexer._write_if_changed(paths.workspace_inventory_path, rendered)

    @classmethod
    def _load_cached_sha_and_manifest(
        cls,
        abs_path: Path,
        st: Any,
        needs_manifest: bool,
        c_lock: threading.Lock,
        sha_cache: Dict[str, Tuple[int, int, str]],
        man_cache: Dict[str, Tuple[int, int, List[Dict[str, Any]]]],
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """Lookup or compute (sha12, static_manifest_rows) cached by mtime_ns and size."""
        resolved_key = str(abs_path.resolve())
        sha12: Optional[str] = None
        static_rows: Optional[List[Dict[str, Any]]] = None
        with c_lock:
            sha_hit = sha_cache.get(resolved_key)
            if sha_hit and sha_hit[0] == st.st_mtime_ns and sha_hit[1] == st.st_size:
                sha12 = sha_hit[2]
            man_hit = man_cache.get(resolved_key)
            if man_hit and man_hit[0] == st.st_mtime_ns and man_hit[1] == st.st_size:
                static_rows = man_hit[2]

        if sha12 is None or (needs_manifest and static_rows is None):
            raw_text = abs_path.read_text(encoding="utf-8", errors="replace")
            sha12 = cls.compute_sha12_text(raw_text)
            parsed_rows = (
                [
                    {
                        "rel_path": item["rel_path"],
                        "lines": item["lines"],
                        "bytes": item["bytes"],
                        "sha256_12": item["sha256_12"],
                    }
                    for item in cls.parse_bundle_manifest_entries(raw_text, paths=None)
                ]
                if needs_manifest
                else []
            )
            with c_lock:
                sha_cache[resolved_key] = (st.st_mtime_ns, st.st_size, sha12)
                if needs_manifest:
                    man_cache[resolved_key] = (st.st_mtime_ns, st.st_size, parsed_rows)
            static_rows = parsed_rows
        return sha12, static_rows or []

    @classmethod
    def build_file_entry_dict(
        cls,
        paths: WorkspacePaths,
        abs_path: Path,
        category: str,
        external_only: bool = False,
        bridge_cls: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Build structured metadata, sha256_12, and optional METACLAW manifest_files."""
        if not abs_path.is_file():
            return None
        _b_lock, c_lock, sha_cache, man_cache, max_bytes = cls._resolve_state_seams(
            bridge_cls=bridge_cls
        )
        try:
            st = abs_path.stat()
            if st.st_size > max_bytes:
                return None
            needs_manifest = category in ("bundle", "pack", "external_pack") or abs_path.name.endswith(
                (
                    ProjectBundler.BUNDLE_SUFFIX,
                    ProjectBundler.BUNDLE_ALL_SUFFIX,
                    ProjectBundler.DATA_BUNDLE_SUFFIX,
                    ProjectBundler.PACK_SUFFIX,
                )
            )
            sha12, static_rows = cls._load_cached_sha_and_manifest(
                abs_path, st, needs_manifest, c_lock, sha_cache, man_cache
            )
        except OSError:
            return None

        entry: Dict[str, Any] = {
            "rel_path": None if external_only else paths.format_rel(abs_path),
            "name": abs_path.name,
            "category": category,
            "bytes": st.st_size,
            "mtime": round(st.st_mtime, 3),
            "mtime_iso": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            "sha256_12": sha12,
        }
        if external_only:
            entry["external_only"] = True

        if static_rows:
            hydrated_rows: List[Dict[str, Any]] = []
            for row in static_rows:
                rel_c = row["rel_path"]
                live_sha: Optional[str] = None
                cand_abs = (paths.projects_root / rel_c).resolve()
                try:
                    cand_abs.relative_to(paths.projects_root)
                    if cand_abs.is_file():
                        live_sha = cls.cached_file_sha12(cand_abs, bridge_cls=bridge_cls)
                except ValueError:
                    live_sha = None
                hydrated_rows.append({**row, "live_disk_sha12": live_sha})
            entry["manifest_files"] = hydrated_rows

        return entry

    @classmethod
    def scan_downloads_metaclaw_packs(
        cls,
        paths: WorkspacePaths,
        downloads_dir: Optional[Path],
        bridge_cls: Any = None,
    ) -> List[Dict[str, Any]]:
        """Perform read-only header scan of METACLAW packs and bundles inside downloads_dir."""
        if downloads_dir is None or not downloads_dir.is_dir():
            return []
        max_age_days = float(
            getattr(bridge_cls, "DOWNLOADS_PACK_MAX_AGE_DAYS", cls.DOWNLOADS_PACK_MAX_AGE_DAYS)
        )
        max_packs = int(getattr(bridge_cls, "MAX_DOWNLOADS_PACKS", cls.MAX_DOWNLOADS_PACKS))
        max_bytes = int(getattr(bridge_cls, "MAX_READ_FILE_BYTES", cls.MAX_READ_FILE_BYTES))
        cutoff = time.time() - (max_age_days * 86400.0)
        candidates: List[Tuple[float, Path]] = []

        try:
            dir_entries = list(downloads_dir.iterdir())
        except OSError:
            return []

        for cand in dir_entries:
            if not cand.is_file() or cand.is_symlink() or cand.name.startswith("."):
                continue
            low = cand.name.lower()
            if low.endswith((".done", ".bak", ".tmp", ".part", ".crdownload", ".quarantined")):
                continue
            if cand.suffix.lower() not in (".txt", ".md"):
                continue
            try:
                st = cand.stat()
                if st.st_size <= 0 or st.st_size > max_bytes or st.st_mtime < cutoff:
                    continue
                with cand.open("rb") as fh:
                    head = fh.read(64)
            except OSError:
                continue
            if head.lstrip().startswith(b"# METACLAW "):
                candidates.append((st.st_mtime, cand))

        candidates.sort(key=lambda x: x[0], reverse=True)
        results: List[Dict[str, Any]] = []
        for _mt, cand_path in candidates[: max_packs]:
            meta = cls.build_file_entry_dict(
                paths,
                cand_path,
                category="external_pack",
                external_only=True,
                bridge_cls=bridge_cls,
            )
            if meta is not None:
                results.append(meta)
        return results

    @classmethod
    def _collect_project_and_rfq_candidates(
        cls,
        paths: WorkspacePaths,
        formal_projects: Sequence[str],
        add_candidate: Any,
    ) -> None:
        """Collect per-project bundles, docs, root configs, packs, and RFQ specs."""
        for proj in formal_projects:
            p_root = paths.projects_root / proj
            add_candidate(p_root / f"{proj}{ProjectBundler.BUNDLE_SUFFIX}", "bundle")
            add_candidate(p_root / f"{proj}{ProjectBundler.BUNDLE_ALL_SUFFIX}", "bundle")
            add_candidate(p_root / f"{proj}{ProjectBundler.DATA_BUNDLE_SUFFIX}", "bundle")

            docs_dir = p_root / "docs"
            if docs_dir.is_dir():
                for doc_md in sorted(docs_dir.glob("*.md")):
                    add_candidate(doc_md, "doc")

            for cfg_name in ProjectBundler.ROOT_CONFIG_FILES:
                add_candidate(p_root / cfg_name, "config")

            for pack_p in sorted(p_root.glob(f"*{ProjectBundler.PACK_SUFFIX}")):
                add_candidate(pack_p, "pack")

        for root_pack in sorted(paths.projects_root.glob(f"*{ProjectBundler.PACK_SUFFIX}")):
            add_candidate(root_pack, "pack")

        if paths.packs_dir.is_dir():
            for attach_pack in sorted(paths.packs_dir.iterdir(), key=lambda p: p.name):
                if (
                    attach_pack.is_file()
                    and not attach_pack.name.startswith(".")
                    and attach_pack.suffix.lower() in (".txt", ".md")
                ):
                    add_candidate(attach_pack, "pack")

        if paths.projects_root.is_dir():
            for child in sorted(paths.projects_root.iterdir(), key=lambda p: p.name):
                if not child.is_dir() or child.name.startswith((".", "_")):
                    continue
                rfq_dir = child / "data" / "mail"
                if not rfq_dir.is_dir():
                    continue
                for rfq_cfg in ("rfq_config.json", "rfq_template.txt"):
                    add_candidate(rfq_dir / rfq_cfg, "config")
                for rfq_spec in (
                    "PENDING_DRAFT_PROMPT.md",
                    "VENDOR_QUOTES_VS_BOM.md",
                    "CONTACTS_SUMMARY.md",
                    "contacts_ledger.json",
                    "STATUS_DASHBOARD.md",
                    "BOUNCE_REPORT.md",
                    "rfq_vendors.json",
                ):
                    add_candidate(rfq_dir / rfq_spec, "spec")
                contacts_sub = rfq_dir / "contacts"
                if contacts_sub.is_dir():
                    for shard_json in sorted(contacts_sub.glob("*.json")):
                        if not shard_json.name.startswith("."):
                            add_candidate(shard_json, "spec")

    @classmethod
    def _collect_domain_and_manifest_candidates(
        cls,
        paths: WorkspacePaths,
        add_candidate: Any,
    ) -> None:
        """Collect active domain specs, sprint/test logs, and project_state.json files."""
        ver = paths.detect_active_version()
        pref = paths.domain_project
        d_dir = paths.domain_data_dir
        domain_specs = (
            d_dir / f"{pref}_llm_v{ver}.md",
            d_dir / f"{pref}_master_v{ver}_addendum.md",
            d_dir / f"{pref}_master_v{ver}.md",
            d_dir / "meta_operations_manual.md",
            paths.domain_todo_dir / f"{pref}_todo_v{ver}.md",
            paths.domain_todo_dir / f"{pref}_playbook_v{ver}.md",
            d_dir / f"{pref}_cpa_v{ver}.json",
            d_dir / f"{pref}_pr_v{ver}.md",
        )
        for spec_p in domain_specs:
            add_candidate(spec_p, "spec")

        add_candidate(paths.last_sprint_actions_path, "doc")
        add_candidate(paths.last_test_output_path, "test_log")
        add_candidate(paths.latest_issue_bundle_path, "test_log")

        manifest_p = paths.find_manifest_path()
        if manifest_p is not None:
            try:
                m_obj = json.loads(manifest_p.read_text(encoding="utf-8"))
                projs = m_obj.get("projects", {}) if isinstance(m_obj, dict) else {}
                for p_meta in projs.values() if isinstance(projs, dict) else ():
                    f_map = p_meta.get("files", {}) if isinstance(p_meta, dict) else {}
                    for info in f_map.values() if isinstance(f_map, dict) else ():
                        res_rel = info.get("resolved_path") if isinstance(info, dict) else None
                        if isinstance(res_rel, str) and res_rel:
                            cand_p = paths.projects_root / res_rel
                            if cand_p.suffix.lower() not in (".png", ".pdf", ".xlsx", ".m4a"):
                                add_candidate(cand_p, "spec")
            except Exception:
                pass

    @classmethod
    def list_workspace_files(
        cls,
        paths: WorkspacePaths,
        downloads_dir: Optional[Path] = None,
        bridge_cls: Any = None,
        bypass_cache: bool = False,
    ) -> List[Dict[str, Any]]:
        """Collect bundles, inventories, governance docs, configs, RFQ specs, chats, and packs."""
        if not bypass_cache:
            from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

            return BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths,
                downloads_dir,
                lambda: cls.list_workspace_files(paths, downloads_dir, bridge_cls, True),
                bridge_cls,
            )
        formal_projects = WorkspacePaths.discover_formal_projects(paths.projects_root)

        seen_rels: Set[str] = set()
        entries: List[Dict[str, Any]] = []

        def build_entry(
            wp: WorkspacePaths, abs_p: Path, cat: str
        ) -> Optional[Dict[str, Any]]:
            return cls.build_file_entry_dict(wp, abs_p, cat, bridge_cls=bridge_cls)

        def add_candidate(cand: Path, cat: str) -> None:
            if cand.is_symlink() or not cand.is_file():
                return
            rel = paths.format_rel(cand)
            if rel in seen_rels:
                return
            meta = build_entry(paths, cand, cat)
            if meta is not None:
                seen_rels.add(rel)
                entries.append(meta)

        add_candidate(paths.projects_root / "AGENTS.md", "doc")
        for root_doc in (
            "WORKSPACE_INTERFACE.md",
            "WORKSPACE_INVENTORY.md",
            "project_state.json",
            "Makefile",
            ".Makefile.inherit",
        ):
            add_candidate(paths.projects_root / root_doc, "manifest")

        add_candidate(paths.probe_allowlist_path, "config")
        if paths.prompts_dir.is_dir():
            for prompt_md in sorted(paths.prompts_dir.glob("*.md")):
                if not PromptLoader.is_ignored_prompt_file(prompt_md.name):
                    add_candidate(prompt_md, "config")
            snippets_dir = paths.prompts_dir / "snippets"
            if snippets_dir.is_dir():
                for snip_md in sorted(snippets_dir.glob("*.md")):
                    if not PromptLoader.is_ignored_prompt_file(snip_md.name):
                        add_candidate(snip_md, "config")

        cls._collect_project_and_rfq_candidates(paths, formal_projects, add_candidate)
        cls._collect_domain_and_manifest_candidates(paths, add_candidate)

        from mxy.tasks.GeminiChatArchiveService import GeminiChatArchiveService

        GeminiChatArchiveService.append_workspace_entries(paths, entries, seen_rels, build_entry)
        if downloads_dir is not None:
            entries.extend(
                cls.scan_downloads_metaclaw_packs(paths, downloads_dir, bridge_cls=bridge_cls)
            )

        return entries
