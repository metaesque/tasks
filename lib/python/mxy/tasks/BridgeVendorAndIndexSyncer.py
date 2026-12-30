"""Vendor sync, prompt catalog compilation, & post-write index refresh collaborator."""

import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # VendorSyncEngine, PromptSyncEngine  # noqa: E402
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog  # noqa: E402
from .FileAttributionLedger import FileAttributionLedger  # noqa: E402
from .InterfaceGenerator import InterfaceGenerator  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402


class BridgeVendorAndIndexSyncer:
    """Syncs @mxy/core JS vendors, prompt catalogs, and post-write workspace indexes."""

    VENDOR_TRIGGER_FILES = frozenset({
        "core/data/vendor_targets.json",
        "core/data/workspace_root_policy.json",
    })
    STAGE4_BATCH_TOKENS = frozenset({"stage4", "stage-4", "final", "final_gate", "all"})
    TERMINAL_DEFER_STATUSES = frozenset({
        "COMPLETED", "SUPERSEDED", "CANCELLED", "STOPPED", "IDLE",
    })

    @staticmethod
    def resolveVendorEngineCls(bridge_cls: Any = None) -> Any:
        """Resolve VendorSyncEngine via bridge_cls module globals when patched in tests."""
        if bridge_cls is not None:
            mod = sys.modules.get(getattr(bridge_cls, "__module__", ""))
            patched = getattr(mod, "VendorSyncEngine", None) if mod is not None else None
            if patched is not None:
                return patched
        return workspace.VendorSyncEngine

    @classmethod
    def collectProjectsToSync(
        cls,
        paths: WorkspacePaths,
        src_dir: Path,
        cfg: Dict[str, Any],
        written_rels: Sequence[str],
        sync_common_targets: Optional[Sequence[str]],
    ) -> List[str]:
        """Select downstream projects needing @mxy/core JS vendor sync."""
        explicit_set = {
            str(p).strip() for p in (sync_common_targets or ()) if str(p or "").strip()
        }
        touched_common_vendor = any(
            r in cls.VENDOR_TRIGGER_FILES or r.startswith("core/lib/javascript/mxy/core/")
            for r in written_rels
        )
        sync_all_downstream = touched_common_vendor and sync_common_targets is None
        touched_proj_set = {r.split("/", 1)[0] for r in written_rels if "/" in r}
        projects_to_sync: List[str] = []

        for entry in cfg.get("targets") or []:
            if not isinstance(entry, dict):
                continue
            proj = str(entry.get("project") or "").strip()
            dest_rel = str(entry.get("destDir") or "").strip()
            if not proj or not dest_rel or not (paths.projects_root / proj).is_dir():
                continue

            dest_dir = (paths.projects_root / dest_rel).resolve()
            has_missing_dest = False
            if not sync_all_downstream:
                for raw_mod in entry.get("modules") or []:
                    mod_clean = str(raw_mod or "").strip().lstrip("/")
                    if mod_clean and (src_dir / mod_clean).is_file():
                        if not (dest_dir / mod_clean).is_file():
                            has_missing_dest = True
                            break

            if (
                sync_all_downstream
                or proj in explicit_set
                or proj in touched_proj_set
                or has_missing_dest
            ):
                if proj not in projects_to_sync:
                    projects_to_sync.append(proj)

        return projects_to_sync

    @classmethod
    def _autoBumpSyncedMv3Projects(
        cls,
        paths: WorkspacePaths,
        changed_rels: Sequence[str],
        attr_ledger: FileAttributionLedger,
    ) -> List[str]:
        """Auto-bump patch SemVer on MV3 extensions whose vendor digests changed."""
        if not changed_rels:
            return []
        from .ProjectSemverBumper import ProjectSemverBumper

        try:
            bump_res = ProjectSemverBumper(paths).bumpVendorSyncedProjects(
                changed_rels, attr_ledger=attr_ledger
            )
        except Exception:
            return []
        bumped_files = list(bump_res.get("updated_files") or [])
        if bump_res.get("bumped"):
            summary = ", ".join(
                f"{item['project']}={item['version']}"
                for item in bump_res["bumped"]
            )
            print(
                f"  + [sync-vendor] Auto-bumped MV3 SemVer: {summary}",
                flush=True,
            )
        return bumped_files

    @classmethod
    def autoSyncCommonVendors(
        cls,
        paths: WorkspacePaths,
        written_rels: Sequence[str],
        sync_common_targets: Optional[Sequence[str]] = None,
        bridge_cls: Any = None,
    ) -> List[str]:
        """Sync @mxy/core JS vendor copies, stamp attributions, and bump MV3 SemVer."""
        touched_common_vendor = any(
            r in cls.VENDOR_TRIGGER_FILES or r.startswith("core/lib/javascript/mxy/core/")
            for r in written_rels
        )
        if not touched_common_vendor:
            return []

        cfg_path = paths.projects_root / "core" / "data" / "vendor_targets.json"
        src_dir = paths.projects_root / "core" / "lib" / "javascript" / "mxy" / "core"
        if not cfg_path.is_file() or not src_dir.is_dir():
            return []

        engine_cls = cls.resolveVendorEngineCls(bridge_cls)
        try:
            engine = engine_cls(projects_root=paths.projects_root, config_path=cfg_path)
            cfg = engine.load_config()
        except Exception:
            return []

        projects_to_sync = cls.collectProjectsToSync(
            paths, src_dir, cfg, written_rels, sync_common_targets
        )
        if not projects_to_sync:
            return []

        attr_ledger = FileAttributionLedger(paths)
        cand_rels = ["core/lib/javascript/mxy/core/sprint/WorkspaceRootPolicy.js"]
        for entry in cfg.get("targets") or ():
            if isinstance(entry, Mapping) and entry.get("project") in projects_to_sync:
                dest_r = str(entry.get("destDir") or "").strip().rstrip("/")
                for mod in entry.get("modules") or ():
                    cand_rels.append(f"{dest_r}/{str(mod or '').strip().lstrip('/')}")
        pre_shas = {r: attr_ledger.compute_file_sha256(r) for r in cand_rels}

        try:
            res = engine.sync_targets(
                only_projects=projects_to_sync, dry_run=False, prune_stale=True
            )
        except Exception:
            return []

        synced = list(res.get("written") or [])
        changed_synced = [
            rel
            for rel in synced
            if (post_sha := attr_ledger.compute_file_sha256(rel))
            and post_sha != pre_shas.get(rel)
        ]
        stamped = list(dict.fromkeys([*(res.get("generated") or []), *synced]))
        if stamped:
            attr_ledger.record_writes(
                stamped,
                writer_kind=FileAttributionLedger.WRITER_SYNC_VENDOR,
                pre_sha_by_rel=pre_shas,
            )
        if changed_synced:
            cls._autoBumpSyncedMv3Projects(paths, changed_synced, attr_ledger)
        if synced:
            print(
                f"  + [sync-vendor] Auto-synced {len(synced)} common JS file(s) -> "
                f"{', '.join(projects_to_sync)}",
                flush=True,
            )
        return synced

    @classmethod
    def autoSyncPromptCatalogs(
        cls, paths: WorkspacePaths, written_rels: Sequence[str]
    ) -> List[str]:
        """Compile MV3 prompts_catalog.json files and prune config/prompts backups."""
        prompts_dir = paths.projects_root / "config" / "prompts"
        if not prompts_dir.is_dir():
            return []
        suffixes = workspace.PromptSyncEngine.BACKUP_SUFFIXES
        has_backups = any(
            cand.is_file() and cand.name.endswith(suffixes)
            for cand in prompts_dir.rglob("*")
        )
        if not has_backups and not any(
            r.startswith("config/prompts/") for r in written_rels
        ):
            return []
        try:
            res = workspace.PromptSyncEngine(
                projects_root=paths.projects_root
            ).syncTargets(prune_stale=True)
        except Exception:
            return []
        synced = list(res.get("written") or [])
        pruned = list(res.get("pruned") or [])
        if synced or pruned:
            print(
                f"  + [sync-prompts] Auto-synced {len(synced)} prompt catalog(s) "
                f"(pruned {len(pruned)})",
                flush=True,
            )
        return synced

    @staticmethod
    def _resolveActiveSprintId(
        store: Any,
        sprint_id: Optional[str],
        origin_session_id: Optional[str],
        origin_tab_id: Optional[Any],
        origin_chat_scope: Optional[str],
    ) -> Optional[str]:
        """Resolve candidate sprint_id from explicit id, chat scope, or session map."""
        cand_id = store.sanitize_sprint_id(sprint_id) if sprint_id else None
        if cand_id:
            return cand_id
        idx = store.load_active_index()
        scopes_map = idx.get("chat_scopes") if isinstance(idx.get("chat_scopes"), dict) else {}
        sess_map = idx.get("sessions") if isinstance(idx.get("sessions"), dict) else {}
        scope_keys: List[str] = []
        if origin_chat_scope:
            raw_sc = str(origin_chat_scope).strip()
            scope_keys.append(raw_sc)
            san_sc = WorkspacePaths.sanitize_scope_id(raw_sc)
            if san_sc and san_sc not in scope_keys:
                scope_keys.append(san_sc)
        for sk in scope_keys:
            entry = scopes_map.get(sk)
            sid = entry.get("sprint_id") if isinstance(entry, dict) else entry
            if isinstance(sid, str) and sid.strip():
                return sid.strip()
        if origin_session_id is not None or origin_tab_id is not None:
            norm_sess = store.normalize_session_id(
                origin_session_id, origin_tab_id, default_session=""
            )
            for s_key in (norm_sess, str(origin_session_id or "").strip()):
                if not s_key:
                    continue
                entry = sess_map.get(s_key)
                sid = entry.get("sprint_id") if isinstance(entry, dict) else entry
                if isinstance(sid, str) and sid.strip():
                    return sid.strip()
        return None

    @classmethod
    def shouldDeferWorkspaceInterface(
        cls,
        paths: WorkspacePaths,
        origin_session_id: Optional[str] = None,
        origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        pending_parts: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> bool:
        """Return True during intermediate active-sprint batches; False at Stage-4 or non-sprint."""
        if pending_parts:
            return True
        if str(batch_id or "").strip().lower() in cls.STAGE4_BATCH_TOKENS:
            return False
        if not any(
            x is not None and str(x).strip() != ""
            for x in (sprint_id, origin_session_id, origin_tab_id, origin_chat_scope)
        ):
            return False

        from .SprintStateLedger import SprintStateLedger

        store = SprintStateLedger(paths)
        cand_id = cls._resolveActiveSprintId(
            store, sprint_id, origin_session_id, origin_tab_id, origin_chat_scope
        )
        if not cand_id:
            return False
        ledger = store.load_ledger(cand_id)
        if not isinstance(ledger, dict):
            return False
        status = str(ledger.get("status") or "").strip().upper()
        if status in cls.TERMINAL_DEFER_STATUSES or "STAGE4" in status or "FINAL" in status:
            return False
        if status == "AWAITING_MANUAL_ACTIONS":
            return False
        real_batches = [
            b for b in (ledger.get("batches") or [])
            if isinstance(b, dict) and not b.get("synthetic") and str(b.get("id") or "") != "0"
        ]
        if real_batches and all(
            str(b.get("status") or "").strip().upper() in ("DONE", "SKIPPED")
            for b in real_batches
        ):
            return False
        return True

    @staticmethod
    def _syncPublicWorkspaceCli(
        paths: WorkspacePaths, indexer: InterfaceGenerator
    ) -> None:
        """Refresh root WORKSPACE_CLI.md across public repositories only."""
        from .IncrementalIndexCache import IncrementalIndexCache

        gen_ws_cli = getattr(indexer, "generateWorkspaceCli", None)
        if not callable(gen_ws_cli):
            return
        pub = IncrementalIndexCache(paths.projects_root)._filterPublicProjects(
            indexer.discover_formal_projects()
        )
        gen_ws_cli(project_names=pub, refresh_project_clis=False)

    @classmethod
    def refreshIndexesAfterWrite(
        cls,
        paths: WorkspacePaths,
        indexer: InterfaceGenerator,
        active_ver: int,
        touched_projects: Sequence[str],
        eff_written: List[str],
        route_label: str,
        origin_session_id: Optional[str],
        origin_tab_id: Optional[Any],
        bridge_cls: Any = None,
        origin_chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        defer_workspace_interface: Optional[bool] = None,
    ) -> Tuple[int, int]:
        """Refresh project and workspace interface, CLI, and inventory docs."""
        from .BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        t_idx_0 = time.monotonic()
        set_op = getattr(bridge_cls, "_set_active_operation", None)
        if callable(set_op):
            set_op(
                route=route_label, phase="indexing",
                session_id=origin_session_id, tab_id=origin_tab_id,
            )
        attr_ledger = FileAttributionLedger(paths)
        idx_cands: List[str] = [
            "WORKSPACE_INTERFACE.md", "WORKSPACE_CLI.md",
            "WORKSPACE_INVENTORY.md", "project_state.json",
        ]
        for proj_name in touched_projects:
            for leaf in ("INTERFACE.md", "CLI.md", "INVENTORY.md"):
                idx_cands.append(f"{proj_name}/docs/{leaf}")
        pre_idx_shas = {r: attr_ledger.compute_file_sha256(r) for r in idx_cands}

        any_iface_touched = False
        any_cli_touched = any(r in ("Makefile", ".Makefile.inherit") for r in eff_written)
        gen_proj_cli = getattr(indexer, "generateProjectCli", None)
        for proj_name in touched_projects:
            p_dir = paths.projects_root / proj_name
            if not p_dir.is_dir() or p_dir.is_symlink():
                continue
            if (p_dir / "lib").is_dir() or (p_dir / "bin").is_dir():
                indexer.generate_project_interface(proj_name)
                any_iface_touched = True
            if callable(gen_proj_cli) and (
                (p_dir / "bin").is_dir() or (p_dir / "lib").is_dir()
                or (p_dir / "Makefile").is_file()
            ):
                gen_proj_cli(proj_name)
                any_cli_touched = True
            if (p_dir / "docs").is_dir():
                indexer.generate_project_inventory(proj_name)

        eff_defer = (
            cls.shouldDeferWorkspaceInterface(
                paths, origin_session_id=origin_session_id,
                origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope,
                sprint_id=sprint_id, batch_id=batch_id,
            )
            if defer_workspace_interface is None
            else bool(defer_workspace_interface)
        )
        with BridgeConcurrencyCoordinator.index_lock(bridge_cls):
            ws_iface_p = paths.projects_root / InterfaceGenerator.WORKSPACE_INTERFACE_FILENAME
            if any_iface_touched and ws_iface_p.is_file() and not eff_defer:
                BridgeWorkspaceCatalog.stitch_workspace_interface(paths, indexer)
            ws_cli_p = paths.projects_root / getattr(
                InterfaceGenerator, "WORKSPACE_CLI_FILENAME", "WORKSPACE_CLI.md"
            )
            if any_cli_touched and ws_cli_p.is_file() and not eff_defer:
                cls._syncPublicWorkspaceCli(paths, indexer)
            if eff_written and paths.workspace_inventory_path.is_file():
                BridgeWorkspaceCatalog.stitch_workspace_inventory(paths, indexer)
            indexer.refresh_workspace_telemetry(active_ver, written_rel_paths=eff_written)

        changed_idx = [
            r for r in idx_cands
            if (cur_sha := attr_ledger.compute_file_sha256(r)) and cur_sha != pre_idx_shas.get(r)
        ]
        if changed_idx:
            attr_ledger.record_writes(
                changed_idx, writer_kind=FileAttributionLedger.WRITER_AUTO_INDEXER,
                sprint_id=sprint_id, chat_scope=origin_chat_scope,
                batch_id=batch_id, pre_sha_by_rel=pre_idx_shas,
            )
        return int(round((time.monotonic() - t_idx_0) * 1000.0)), 0
