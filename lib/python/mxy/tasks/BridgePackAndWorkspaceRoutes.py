from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .AttachmentMime import AttachmentMime
from .BridgePackSpecBuilder import BridgePackSpecBuilder
from .BridgeRawFileService import BridgeRawFileService
from .BridgeReadFilesService import BridgeReadFilesService
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .InterfaceGenerator import InterfaceGenerator
from .PackHeadroomGuard import PackHeadroomGuard
from .ProjectBundler import ProjectBundler
from .WorkspacePaths import WorkspacePaths

"""HTTP route collaborator for workspace catalog, presets, file reads, and packing."""

"""HTTP route collaborator for workspace catalog, presets, file reads, and packing."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .BridgePackSpecBuilder import BridgePackSpecBuilder
from .BridgeRawFileService import BridgeRawFileService
from .BridgeReadFilesService import BridgeReadFilesService
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .InterfaceGenerator import InterfaceGenerator
from .PackHeadroomGuard import PackHeadroomGuard
from .ProjectBundler import ProjectBundler
from .WorkspacePaths import WorkspacePaths


class BridgePackAndWorkspaceRoutes:
    """Serves /workspace-files, /prompts, /prompt-registry, /presets, /seed-preset, /read-*, & /pack."""

    MAX_READ_FILE_BYTES = BridgeWorkspaceCatalog.MAX_READ_FILE_BYTES
    MAX_READ_SINGLE_FILE_BYTES = BridgeReadFilesService.MAX_READ_SINGLE_FILE_BYTES
    MAX_READ_BATCH_BYTES = BridgeReadFilesService.MAX_READ_BATCH_BYTES

    BINARY_EXTENSIONS: Set[str] = BridgePackSpecBuilder.BINARY_EXTENSIONS

    BINARY_MIME_MAP: Dict[str, str] = BridgePackSpecBuilder.BINARY_MIME_MAP

    KNOWN_MULTI_PROJECT_BASENAMES: Set[str] = BridgePackSpecBuilder.KNOWN_MULTI_PROJECT_BASENAMES

    @staticmethod
    def to_safe_upload_name(raw_name: str) -> str:
        """Mirror GeminiPageRuntime.toSafeUploadName (.json/.dot -> .txt wrapper)."""
        return BridgePackSpecBuilder.toSafeUploadName(raw_name)

    @classmethod
    def is_packable_text_file(cls, file_path: Path) -> bool:
        """Return True if file_path is a UTF-8 text file eligible for multi-file packing."""
        return BridgePackSpecBuilder.isPackableTextFile(file_path)

    @classmethod
    def disambiguate_upload_name(
        cls, rel_path: str, leaf_name: str, colliding_leaf_names_lower: Set[str]
    ) -> str:
        """Apply __ path disambiguation when leaf_name collides or is multi-project."""
        return BridgePackSpecBuilder.disambiguateUploadName(
            rel_path, leaf_name, colliding_leaf_names_lower
        )

    @classmethod
    def _expand_pack_file_list(
        cls, paths: WorkspacePaths, raw_files: List[Any]
    ) -> Tuple[Optional[List[Tuple[str, Path]]], List[str], bool, Optional[Tuple[int, Dict[str, Any]]]]:
        """Expand shorthands and resolve safe workspace target paths for /pack."""
        resolved_items: List[Tuple[str, Path]] = []
        seen_rels: Set[str] = set()
        referenced_bundle_projs: List[str] = []
        has_multipart_chat = False
        bundle_exts = (
            ProjectBundler.BUNDLE_SUFFIX,
            ProjectBundler.BUNDLE_ALL_SUFFIX,
            ProjectBundler.DATA_BUNDLE_SUFFIX,
        )

        for idx, item in enumerate(raw_files, 1):
            if not isinstance(item, str) or not item.strip():
                return None, [], False, (400, {"ok": False, "error": f"files[{idx}] must be a non-empty string."})
            expanded_rels, shorthand_proj, sh_err = paths.expand_attach_shorthands(item.strip())
            if sh_err is not None or not expanded_rels:
                return None, [], False, (400, {"ok": False, "error": sh_err or f"Invalid shorthand: {item!r}"})
            if len(expanded_rels) > 1:
                has_multipart_chat = True
            for expanded_rel in expanded_rels:
                target_p, p_err = paths.resolve_safe_file_target(expanded_rel)
                if p_err is not None or target_p is None:
                    return None, [], False, (400, {"ok": False, "error": p_err or f"Unsafe path: {item!r}"})
                norm_rel = paths.format_rel(target_p)
                if shorthand_proj or target_p.name.lower().endswith(bundle_exts):
                    b_proj = shorthand_proj or (norm_rel.split("/", 1)[0] if "/" in norm_rel else "")
                    if b_proj and b_proj not in referenced_bundle_projs:
                        referenced_bundle_projs.append(b_proj)
                if norm_rel not in seen_rels:
                    seen_rels.add(norm_rel)
                    resolved_items.append((norm_rel, target_p))
        return resolved_items, referenced_bundle_projs, has_multipart_chat, None

    @classmethod
    def _refresh_pack_dependencies_and_stat(
        cls, paths: WorkspacePaths, resolved_items: Sequence[Tuple[str, Path]],
        referenced_bundle_projs: Sequence[str], bridge_cls: Any
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Refresh referenced bundles or root indexes and verify every file exists within size caps."""
        if referenced_bundle_projs:
            ensure_fn = getattr(bridge_cls, "ensure_fresh_project_bundles", None)
            if callable(ensure_fn):
                ensure_fn(paths, referenced_bundle_projs)
            else:
                BridgeWorkspaceCatalog.ensure_fresh_project_bundles(
                    paths, referenced_bundle_projs, bridge_cls=bridge_cls
                )

        seen_rels = {r for r, _ in resolved_items}
        if InterfaceGenerator.WORKSPACE_INTERFACE_FILENAME in seen_rels and not (
            paths.projects_root / InterfaceGenerator.WORKSPACE_INTERFACE_FILENAME
        ).is_file():
            BridgeWorkspaceCatalog.stitch_workspace_interface(paths)

        if (
            InterfaceGenerator.WORKSPACE_INVENTORY_FILENAME in seen_rels
            and not paths.workspace_inventory_path.is_file()
        ):
            BridgeWorkspaceCatalog.stitch_workspace_inventory(paths)

        max_bytes = int(getattr(bridge_cls, "MAX_READ_FILE_BYTES", cls.MAX_READ_FILE_BYTES))
        max_media_bytes = 512 * 1024 * 1024
        for norm_rel, target_p in resolved_items:
            if not target_p.is_file():
                return 400, {"ok": False, "error": f"File not found: {norm_rel}"}
            try:
                st_check = target_p.stat()
            except OSError as exc:
                return 400, {"ok": False, "error": f"Cannot stat {norm_rel}: {exc}"}
            cap_bytes = (
                max_media_bytes
                if BridgeRawFileService.is_binary_media_path(target_p)
                else max_bytes
            )
            if st_check.st_size > cap_bytes:
                return 413, {
                    "ok": False,
                    "error": f"File too large ({st_check.st_size} bytes): {norm_rel}",
                }
        return None

    @classmethod
    def execute_pack_request(
        cls,
        paths: WorkspacePaths,
        raw_files: Any,
        mode: str = "auto",
        pack_name: Optional[Any] = None,
        verbose: Optional[bool] = None,
        bridge_cls: Any = None,
        prune_routers: bool = False,
        active_files: Optional[Sequence[str]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Expand shorthands, refresh bundles, and return packed or raw file_specs."""
        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        valid_res, val_err = BridgePackSpecBuilder.validatePackInputs(
            paths, raw_files, mode=mode, pack_name=pack_name, active_files=active_files
        )
        if val_err is not None or valid_res is None:
            return val_err or (400, {"ok": False, "error": "Invalid pack request."})
        clean_mode, safe_pack_name = valid_res

        resolved_items, ref_projs, has_multipart_chat, exp_err = cls._expand_pack_file_list(paths, raw_files)
        if exp_err is not None or resolved_items is None:
            return exp_err or (400, {"ok": False, "error": "Invalid pack files."})
        stat_err = cls._refresh_pack_dependencies_and_stat(paths, resolved_items, ref_projs, bridge_cls)
        if stat_err is not None:
            return stat_err
        pruned_files: List[str] = []
        if prune_routers:
            resolved_items, pruned_files = PackHeadroomGuard.prune_seed_or_handoff_items(
                resolved_items, active_files=list(active_files or ()), reserve_pack_overhead=True
            )

        asm_res, asm_err = BridgePackSpecBuilder.assemblePackSpecs(
            paths, resolved_items, clean_mode, safe_pack_name, has_multipart_chat, bridge_cls=bridge_cls
        )
        if asm_err is not None or asm_res is None:
            return asm_err or (400, {"ok": False, "error": "Failed assembling pack specs."})
        should_pack_text, pack_rel_path, pack_file_pad, file_specs = asm_res
        guard_meta = PackHeadroomGuard.compute_pack_guard_metadata(resolved_items, file_specs)
        if is_verbose:
            print(
                f"  > [pack] mode={clean_mode} packed={should_pack_text} "
                f"inputs={len(resolved_items)} -> {len(file_specs)} spec(s) "
                f"bytes={guard_meta['total_pack_bytes']}",
                flush=True,
            )
        return 200, {
            "ok": True,
            "mode": clean_mode,
            "packed": should_pack_text,
            "pack_rel_path": pack_rel_path,
            "file_pad": pack_file_pad,
            "file_pads": [s["file_pad"] for s in file_specs if s.get("file_pad")],
            "resolved_files": [rel for rel, _ in resolved_items],
            "pruned_files": pruned_files,
            "file_specs": file_specs,
            **guard_meta,
        }

    @classmethod
    def execute_read_files_request(
        cls,
        paths: WorkspacePaths,
        raw_files: Any = None,
        raw_text: Optional[str] = None,
        verbose: Optional[bool] = None,
        bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Delegate /read-files execution to BridgeReadFilesService with binary guard."""
        return BridgeReadFilesService.execute_read_files_request(
            paths,
            raw_files=raw_files,
            raw_text=raw_text,
            verbose=verbose,
            bridge_cls=bridge_cls,
            is_text_file_fn=cls.is_packable_text_file,
        )

    @classmethod
    def execute_count_tokens_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """Count Gemini tokens for text, batch texts, or turn parts via GeminiTokenCounter."""
        import sys

        common_lib = paths.projects_root / "core" / "lib" / "python"
        if common_lib.is_dir() and str(common_lib) not in sys.path:
            sys.path.insert(0, str(common_lib))
        from mxy.core.workspace.GeminiTokenCounter import GeminiTokenCounter

        default_ctr = GeminiTokenCounter.get_default()
        counter = (
            default_ctr
            if default_ctr.projects_root.resolve() == paths.projects_root.resolve()
            else GeminiTokenCounter(projects_root=paths.projects_root)
        )
        is_code = bool(body.get("is_code", False))
        prefer_online = bool(body.get("prefer_online", False))
        model = str(body.get("model") or GeminiTokenCounter.DEFAULT_REST_MODEL)

        if "texts" in body:
            raw_texts = body.get("texts")
            if not isinstance(raw_texts, list):
                return 400, {"ok": False, "error": "'texts' must be a list of strings."}
            batch_res = counter.count_batch(
                [str(item or "") for item in raw_texts],
                is_code=is_code, prefer_online=prefer_online, model=model,
            )
            return 200, {"ok": True, **batch_res}

        turn_keys = ("prompt_markdown", "prompt_text", "thinking_markdown", "response_markdown", "response_text")
        if any(k in body for k in turn_keys):
            p_txt = str(body.get("prompt_markdown") if body.get("prompt_markdown") is not None else (body.get("prompt_text") or ""))
            t_txt = str(body.get("thinking_markdown") or "")
            r_txt = str(body.get("response_markdown") if body.get("response_markdown") is not None else (body.get("response_text") or ""))
            parts_res = counter.count_turn_parts(
                prompt_text=p_txt, thinking_text=t_txt, response_text=r_txt,
                prefer_online=prefer_online, model=model,
            )
            return 200, {"ok": True, **parts_res}

        if "text" not in body:
            return 400, {"ok": False, "error": "Provide 'text', 'texts', or turn markdown fields."}
        tok, src = counter.count_text(
            str(body.get("text") or ""), is_code=is_code, prefer_online=prefer_online, model=model
        )
        return 200, {"ok": True, "tokens": tok, "total_tokens": tok, "token_count_source": src}

    @classmethod
    def handle_get_route(
        cls,
        handler: Any,
        route: str,
        query_params: Dict[str, List[str]],
        origin: str,
        active_version: int,
    ) -> bool:
        """Dispatch GET /workspace-files, /prompts, /prompt-registry, & /presets."""
        if route == "/workspace-files":
            list_fn = getattr(handler, "list_workspace_files", None)
            files = (
                list_fn(handler.paths, downloads_dir=handler.downloads_dir)
                if callable(list_fn)
                else BridgeWorkspaceCatalog.list_workspace_files(
                    handler.paths, downloads_dir=handler.downloads_dir, bridge_cls=type(handler)
                )
            )
            handler._send_json(200, {"ok": True, "active_version": active_version, "files": files}, origin)
            return True
        if route == "/prompts":
            load_fn = getattr(handler, "load_canonical_prompts", None)
            payload = load_fn(handler.paths) if callable(load_fn) else BridgeWorkspaceCatalog.load_canonical_prompts(handler.paths)
            handler._send_json(200, payload, origin)
            return True
        if route == "/prompt-registry":
            reg_fn = getattr(handler, "load_prompt_registry_response", None)
            st_code, payload_pr = (
                reg_fn(handler.paths, query_params)
                if callable(reg_fn)
                else BridgeWorkspaceCatalog.load_prompt_registry_response(handler.paths, query_params)
            )
            handler._send_json(st_code, payload_pr, origin)
            return True
        if route == "/presets":
            from mxy import tasks

            st_ps, payload_ps = tasks.ChatPresetCatalog.handle_get_presets(handler.paths, query_params)
            handler._send_json(st_ps, payload_ps, origin)
            return True
        return False

    @classmethod
    def _record_session_reads(
        cls,
        handler: Any,
        read_specs: Sequence[str],
        req_session_id: Any,
        req_tab_id: Any,
        req_chat_scope: Any,
    ) -> None:
        """Record read specs onto WorkspaceSessionBroker when session_id or tab_id is supplied."""
        if not read_specs:
            return
        get_broker = getattr(handler, "_get_session_broker", None)
        if callable(get_broker):
            broker = get_broker(handler.paths)
        else:
            from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker

            broker = WorkspaceSessionBroker(handler.paths.with_scope(None))
        broker.record_reads(
            str(req_session_id) if req_session_id is not None else None,
            list(read_specs),
            tab_id=req_tab_id,
            chat_scope=str(req_chat_scope) if req_chat_scope is not None else None,
        )

    @classmethod
    def _handle_read_single_file(
        cls,
        handler: Any,
        body: Dict[str, Any],
        origin: str,
        has_sess: bool,
        req_session_id: Any,
        req_tab_id: Any,
        req_chat_scope: Any,
    ) -> None:
        """Serve POST /read-file with bundle freshness check and normalized MIME."""
        rel_path = str(body.get("rel_path") or "").strip()
        target_p, p_err = handler.paths.resolve_safe_file_target(rel_path)
        if p_err is not None or target_p is None:
            handler._send_json(400, {"ok": False, "error": p_err or "Unsafe path"}, origin)
            return

        if target_p.name.lower().endswith(
            (
                ProjectBundler.BUNDLE_SUFFIX,
                ProjectBundler.BUNDLE_ALL_SUFFIX,
                ProjectBundler.DATA_BUNDLE_SUFFIX,
            )
        ):
            resolved_rel = handler.paths.format_rel(target_p)
            if "/" in resolved_rel:
                proj_slug = resolved_rel.split("/", 1)[0]
                ensure_fn = getattr(handler, "ensure_fresh_project_bundles", None)
                if callable(ensure_fn):
                    ensure_fn(handler.paths, [proj_slug])
                else:
                    BridgeWorkspaceCatalog.ensure_fresh_project_bundles(
                        handler.paths, [proj_slug], bridge_cls=type(handler)
                    )

        if not target_p.is_file():
            handler._send_json(404, {"ok": False, "error": f"File not found: {rel_path}"}, origin)
            return

        max_bytes = int(getattr(handler, "MAX_READ_FILE_BYTES", cls.MAX_READ_FILE_BYTES))
        st = target_p.stat()
        if st.st_size > max_bytes:
            handler._send_json(
                413, {"ok": False, "error": f"File too large: {st.st_size} bytes"}, origin
            )
            return

        content = target_p.read_text(encoding="utf-8", errors="replace")
        manifest_files = BridgeWorkspaceCatalog.parse_bundle_manifest_entries(
            content, paths=handler.paths, bridge_cls=type(handler)
        )
        norm_rel = handler.paths.format_rel(target_p)
        if has_sess:
            read_specs = [norm_rel] + [m["rel_path"] for m in manifest_files if m.get("rel_path")]
            cls._record_session_reads(
                handler, read_specs, req_session_id, req_tab_id, req_chat_scope
            )

        norm_mime = AttachmentMime.normalizeMimeType(target_p, file_path=target_p)
        resp_payload: Dict[str, Any] = {
            "ok": True,
            "rel_path": norm_rel,
            "name": target_p.name,
            "bytes": st.st_size,
            "mtime": round(st.st_mtime, 3),
            "sha256_12": BridgeWorkspaceCatalog.compute_sha12_text(content),
            "mimeType": norm_mime,
            "mime_type": norm_mime,
            "content": content,
        }
        if manifest_files:
            resp_payload["manifest_files"] = manifest_files
        handler._send_json(200, resp_payload, origin)

    @classmethod
    def _handle_post_read_files(
        cls,
        handler: Any,
        body: Dict[str, Any],
        origin: str,
        has_sess: bool,
        req_session_id: Any,
        req_tab_id: Any,
        req_chat_scope: Any,
    ) -> None:
        """Serve POST /read-files and record resolved file or #Symbol specs onto session broker."""
        raw_text_arg = body.get("raw_text")
        read_fn = getattr(handler, "execute_read_files_request", None)
        if callable(read_fn):
            status_code, resp = read_fn(
                handler.paths,
                raw_files=body.get("files"),
                raw_text=str(raw_text_arg) if raw_text_arg is not None else None,
                verbose=bool(getattr(handler, "verbose", False)),
            )
        else:
            status_code, resp = cls.execute_read_files_request(
                handler.paths,
                raw_files=body.get("files"),
                raw_text=str(raw_text_arg) if raw_text_arg is not None else None,
                verbose=bool(getattr(handler, "verbose", False)),
                bridge_cls=type(handler),
            )
        if status_code == 200 and has_sess:
            specs = [
                (f"{it['rel_path']}#{it['symbol']}" if it.get("symbol") else it.get("rel_path", ""))
                for it in (resp.get("files") or [])
                if isinstance(it, dict) and it.get("rel_path")
            ]
            cls._record_session_reads(handler, specs, req_session_id, req_tab_id, req_chat_scope)
        handler._send_json(status_code, resp, origin)

    @classmethod
    def handle_post_route(
        cls,
        handler: Any,
        route: str,
        body: Dict[str, Any],
        origin: str,
        req_session_id: Any = None,
        req_tab_id: Any = None,
        req_chat_scope: Any = None,
    ) -> bool:
        """Dispatch POST /seed-preset, /count-tokens, /read-*, and /pack routes."""
        has_sess = req_session_id is not None or req_tab_id is not None
        if route == "/count-tokens":
            ct_fn = getattr(handler, "execute_count_tokens_request", None) or cls.execute_count_tokens_request
            st_ct, pay_ct = ct_fn(handler.paths, body)
            handler._send_json(st_ct, pay_ct, origin)
            return True
        if route == "/seed-preset":
            from mxy import tasks

            pack_fn = getattr(handler, "execute_pack_request", None) or cls.execute_pack_request
            st_sp, pay_sp = tasks.ChatPresetCatalog.handle_post_seed_preset(handler.paths, body, pack_fn)
            if st_sp == 200 and has_sess and pay_sp.get("resolved_files"):
                cls._record_session_reads(
                    handler, list(pay_sp["resolved_files"]), req_session_id, req_tab_id, req_chat_scope
                )
            handler._send_json(st_sp, pay_sp, origin)
            return True
        if route == "/read-file":
            cls._handle_read_single_file(handler, body, origin, has_sess, req_session_id, req_tab_id, req_chat_scope)
            return True
        if route == "/read-files":
            cls._handle_post_read_files(handler, body, origin, has_sess, req_session_id, req_tab_id, req_chat_scope)
            return True
        if route == "/pack":
            pack_fn = getattr(handler, "execute_pack_request", None)
            mode_arg = str(body.get("mode") or "auto")
            verb = bool(getattr(handler, "verbose", False))
            prune_arg = bool(body.get("prune_routers") or body.get("dedupe_routers"))
            active_arg = body.get("active_files")
            prune_kw = {"prune_routers": prune_arg, "active_files": active_arg} if (prune_arg or active_arg is not None) else {}
            status_code, resp = (
                pack_fn(handler.paths, raw_files=body.get("files"), mode=mode_arg, pack_name=body.get("pack_name"), verbose=verb, **prune_kw)
                if callable(pack_fn)
                else cls.execute_pack_request(
                    handler.paths, raw_files=body.get("files"), mode=mode_arg,
                    pack_name=body.get("pack_name"), verbose=verb, bridge_cls=type(handler),
                    prune_routers=prune_arg, active_files=active_arg,
                )
            )
            if status_code == 200 and has_sess and resp.get("resolved_files"):
                cls._record_session_reads(handler, list(resp["resolved_files"]), req_session_id, req_tab_id, req_chat_scope)
            handler._send_json(status_code, resp, origin)
            return True
        return False
