"""Upload-name disambiguation, packability, and file_spec builder for /pack."""

import base64
import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .AttachmentMime import AttachmentMime
from .BridgeRawFileService import BridgeRawFileService
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .CaptureParser import CaptureParser
from .PackHeadroomGuard import PackHeadroomGuard
from .ProjectBundler import ProjectBundler
from .WorkspacePaths import WorkspacePaths


class BridgePackSpecBuilder:
    """Builds disambiguated text, binary media, and packed file_specs for /pack."""

    BINARY_EXTENSIONS: Set[str] = AttachmentMime.BINARY_EXTENSIONS

    BINARY_MIME_MAP: Dict[str, str] = AttachmentMime.BINARY_MIME_MAP

    KNOWN_MULTI_PROJECT_BASENAMES: Set[str] = {
        "agents.md", "design.md", "decisions.md", "implementation.md", "roadmap.md",
        "changelog.md", "interface.md", "inventory.md", "makefile", ".makefile.inherit",
        "project.json", "package.json", "manifest.json", "pyproject.toml", "requirements.txt",
        "rfq_config.json", "rfq_template.txt", "rfq_vendors.json",
        "vendor_quotes_ledger.json", "vendor_quotes_vs_bom.md",
        "contacts_ledger.json", "contacts_summary.md",
        "pending_draft_prompt.md", "status_dashboard.md", "bounce_report.md",
    }

    @staticmethod
    def toSafeUploadName(raw_name: str) -> str:
        """Mirror GeminiPageRuntime.toSafeUploadName (.json/.dot -> .txt wrapper)."""
        clean = str(raw_name or "").rsplit("/", 1)[-1].strip() or "attachment.txt"
        low = clean.lower()
        if (low.endswith(".dot") or low.endswith(".json")) and not low.endswith(".txt"):
            return f"{clean}.txt"
        return clean

    @classmethod
    def isPackableTextFile(cls, file_path: Path) -> bool:
        """Return True if file_path is a UTF-8 text file eligible for multi-file packing."""
        return AttachmentMime.isUtf8TextFile(file_path)

    @classmethod
    def disambiguateUploadName(
        cls, rel_path: str, leaf_name: str, colliding_leaf_names_lower: Set[str]
    ) -> str:
        """Apply __ path disambiguation when leaf_name collides or is multi-project."""
        clean_rel = str(rel_path or "").strip().lstrip("./").lstrip("/")
        clean_leaf = str(leaf_name or clean_rel.rsplit("/", 1)[-1] or "attachment.txt").strip()
        if not clean_rel or "/" not in clean_rel:
            return clean_leaf
        low_leaf = clean_leaf.lower()
        safe_low = cls.toSafeUploadName(clean_leaf).lower()
        if (
            low_leaf in cls.KNOWN_MULTI_PROJECT_BASENAMES
            or low_leaf in colliding_leaf_names_lower
            or safe_low in colliding_leaf_names_lower
        ):
            return clean_rel.replace("/", "__")
        return clean_leaf

    @staticmethod
    def validatePackInputs(
        paths: WorkspacePaths,
        raw_files: Any,
        mode: str = "auto",
        pack_name: Optional[Any] = None,
        active_files: Optional[Sequence[str]] = None,
    ) -> Tuple[Optional[Tuple[str, str]], Optional[Tuple[int, Dict[str, Any]]]]:
        """Validate /pack mode, pack_name, files list, and optional active_files."""
        clean_mode = str(mode or "auto").strip().lower()
        if clean_mode not in CaptureParser.VALID_ATTACH_MODES:
            return None, (
                400,
                {"ok": False, "error": f"Invalid pack mode {mode!r}; expected 'auto', 'pack', or 'individual'."},
            )
        if pack_name is not None and not isinstance(pack_name, str):
            return None, (400, {"ok": False, "error": "'pack_name' must be a string."})
        safe_pack_name, name_err = paths.sanitize_pack_filename(pack_name, default_name="attach_pack.txt")
        if name_err is not None or safe_pack_name is None:
            return None, (400, {"ok": False, "error": name_err or "Invalid pack_name."})
        if not isinstance(raw_files, list) or len(raw_files) == 0:
            return None, (
                400,
                {"ok": False, "error": "'files' must be a non-empty list of workspace paths or @bundle shorthands."},
            )
        if active_files is not None and not isinstance(active_files, (list, tuple, set)):
            return None, (400, {"ok": False, "error": "'active_files' must be a list of workspace paths."})
        return (clean_mode, safe_pack_name), None

    @classmethod
    def buildSingleBinarySpec(
        cls,
        paths: WorkspacePaths,
        norm_rel: str,
        bin_p: Path,
        colliding_leaves: Set[str],
        bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Build a streaming binary media spec or inline base64 binary spec."""
        st = bin_p.stat()
        upload_name = cls.disambiguateUploadName(norm_rel, bin_p.name, colliding_leaves)
        safe_name = cls.toSafeUploadName(upload_name)
        if BridgeRawFileService.is_binary_media_path(bin_p):
            cached_sha12 = BridgeWorkspaceCatalog.cached_file_sha12(bin_p, bridge_cls=bridge_cls)
            bin_spec = BridgeRawFileService.build_binary_file_spec(
                paths, bin_p, rel_path=norm_rel, upload_name=upload_name, sha256_12=cached_sha12,
            )
            bin_spec.update({
                "uploadName": upload_name, "safeName": safe_name, "orig_name": bin_p.name,
                "bytes": bin_spec["size_bytes"], "mtime": round(st.st_mtime, 3),
                "mimeType": bin_spec["mime_type"], "isActualUpload": True,
            })
            if upload_name == bin_p.name == safe_name:
                bin_spec["localPath"] = str(bin_p.resolve())
            return bin_spec

        raw_bytes = bin_p.read_bytes()
        bin_mime = AttachmentMime.normalizeMimeType(bin_p)
        inline_spec: Dict[str, Any] = {
            "name": upload_name, "uploadName": upload_name, "safeName": safe_name,
            "orig_name": bin_p.name, "rel_path": norm_rel, "bytes": len(raw_bytes),
            "mtime": round(st.st_mtime, 3), "sha256_12": hashlib.sha256(raw_bytes).hexdigest()[:12],
            "encoding": "base64",
            "mimeType": bin_mime,
            "mime_type": bin_mime,
            "content": base64.b64encode(raw_bytes).decode("ascii"), "isActualUpload": True,
        }
        if upload_name == bin_p.name == safe_name:
            inline_spec["localPath"] = str(bin_p.resolve())
        return inline_spec

    @classmethod
    def buildIndividualSpecs(
        cls,
        paths: WorkspacePaths,
        text_items: Sequence[Tuple[str, Path]],
        binary_items: Sequence[Tuple[str, Path]],
        include_text: bool,
        bridge_cls: Any = None,
    ) -> List[Dict[str, Any]]:
        """Build individual text, streaming binary media, and base64 binary specs."""
        candidates = [*text_items, *binary_items] if include_text else list(binary_items)
        leaf_counts: Dict[str, int] = {}
        for _rel, tp in candidates:
            low_l, safe_l = tp.name.lower(), cls.toSafeUploadName(tp.name).lower()
            leaf_counts[low_l] = leaf_counts.get(low_l, 0) + 1
            if safe_l != low_l:
                leaf_counts[safe_l] = leaf_counts.get(safe_l, 0) + 1
        colliding_leaves = {k for k, cnt in leaf_counts.items() if cnt > 1}

        specs: List[Dict[str, Any]] = []
        if include_text:
            for norm_rel, target_p in text_items:
                raw_disk = target_p.read_text(encoding="utf-8", errors="replace")
                safe_txt = ProjectBundler.redact_bundle_secrets(
                    raw_disk.replace("\r\n", "\n").replace("\r", "\n"), norm_rel
                )
                st = target_p.stat()
                manifest_files = BridgeWorkspaceCatalog.parse_bundle_manifest_entries(
                    safe_txt, paths=paths, bridge_cls=bridge_cls
                )
                upload_name = cls.disambiguateUploadName(norm_rel, target_p.name, colliding_leaves)
                text_mime = AttachmentMime.normalizeMimeType(target_p, file_path=target_p)
                spec_entry: Dict[str, Any] = {
                    "name": upload_name, "uploadName": upload_name,
                    "safeName": cls.toSafeUploadName(upload_name), "orig_name": target_p.name,
                    "rel_path": norm_rel, "bytes": len(safe_txt.encode("utf-8")),
                    "mtime": round(st.st_mtime, 3),
                    "sha256_12": BridgeWorkspaceCatalog.compute_sha12_text(safe_txt),
                    "encoding": "utf-8", "mimeType": text_mime, "mime_type": text_mime,
                    "content": safe_txt, "isActualUpload": True,
                }
                hr_tag = PackHeadroomGuard.format_path_headroom_tag(
                    norm_rel, PackHeadroomGuard.count_text_lines(safe_txt)
                )
                if hr_tag:
                    spec_entry["oo_headroom"] = hr_tag
                if (
                    safe_txt == raw_disk
                    and upload_name == target_p.name == spec_entry["safeName"]
                    and AttachmentMime.allowsLocalPathUpload(target_p)
                ):
                    spec_entry["localPath"] = str(target_p.resolve())
                if manifest_files:
                    spec_entry["manifest_files"] = manifest_files
                specs.append(spec_entry)

        for norm_rel, bin_p in binary_items:
            specs.append(cls.buildSingleBinarySpec(paths, norm_rel, bin_p, colliding_leaves, bridge_cls))
        return specs

    @classmethod
    def assemblePackSpecs(
        cls,
        paths: WorkspacePaths,
        resolved_items: Sequence[Tuple[str, Path]],
        clean_mode: str,
        safe_pack_name: str,
        has_multipart_chat: bool,
        bridge_cls: Any = None,
    ) -> Tuple[Optional[Tuple[bool, Optional[str], Optional[Dict[str, Any]], List[Dict[str, Any]]]], Optional[Tuple[int, Dict[str, Any]]]]:
        """Partition text/binary items, enforce tray cap, and build packed/individual specs."""
        text_items = [(r, tp) for r, tp in resolved_items if cls.isPackableTextFile(tp)]
        binary_items = [(r, tp) for r, tp in resolved_items if not cls.isPackableTextFile(tp)]
        should_pack_text = (
            not has_multipart_chat and len(text_items) >= 2 and clean_mode == "auto"
        ) or (len(text_items) >= 1 and clean_mode == "pack")
        planned_count = (1 if should_pack_text else len(text_items)) + len(binary_items)
        if planned_count > CaptureParser.MAX_INDIVIDUAL_ATTACH_FILES:
            return None, (
                400,
                {
                    "ok": False,
                    "error": (
                        f"Attachment count ({planned_count}) exceeds Gemini's "
                        f"{CaptureParser.MAX_INDIVIDUAL_ATTACH_FILES}-file tray limit; "
                        "use mode='auto' or 'pack'."
                    ),
                },
            )
        file_specs: List[Dict[str, Any]] = []
        pack_rel_path: Optional[str] = None
        pack_file_pad: Optional[Dict[str, Any]] = None
        if should_pack_text:
            pack_spec, pack_rel_path, pack_err = PackHeadroomGuard.build_packed_text_spec(
                paths, text_items, safe_pack_name, cls.toSafeUploadName, bridge_cls=bridge_cls,
            )
            if pack_err is not None or pack_spec is None:
                return None, (400, {"ok": False, "error": pack_err or "Failed packing text files."})
            pack_file_pad = pack_spec.get("file_pad")
            file_specs.append(pack_spec)
        file_specs.extend(
            cls.buildIndividualSpecs(
                paths, text_items, binary_items, include_text=(not should_pack_text), bridge_cls=bridge_cls,
            )
        )
        return (should_pack_text, pack_rel_path, pack_file_pad, file_specs), None
