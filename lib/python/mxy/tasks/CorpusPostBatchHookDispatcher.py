"""Dispatches POST /corpus-hook built-ins and plugins with lazy audiox hooks."""

from __future__ import annotations

import importlib
import json
import re
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter

from .CaptureDirectiveValidator import CaptureDirectiveValidator
from .CodeValidator import CodeValidator
from .SprintArchetypeValidator import SprintArchetypeValidator
from .SprintStateLedger import SprintStateLedger
from .WorkspacePaths import WorkspacePaths

HookCallback = Callable[[WorkspacePaths, Dict[str, Any]], Dict[str, Any]]
AudioxLoader = Callable[[WorkspacePaths], Optional[Any]]


class CorpusPostBatchHookDispatcher:
    """Executes built-in and custom post-batch corpus hooks for POST /corpus-hook."""

    HOOK_TRANSCRIBE_CHUNK = "transcribe_chunk"
    HOOK_CORPUS_LAYER_A = "corpus_layer_a"
    HOOK_CORPUS_LAYER_B = "corpus_layer_b"
    BUILTIN_HOOKS = frozenset({
        HOOK_TRANSCRIBE_CHUNK,
        HOOK_CORPUS_LAYER_A,
        HOOK_CORPUS_LAYER_B,
    })

    _HOOK_LOCK = threading.Lock()
    _CUSTOM_HOOKS: Dict[str, HookCallback] = {}
    _PART_MD_RE = re.compile(
        r"^part_?(\d+)_of_(\d+)(?!\d)(?:[._-].*)?\.md$", re.IGNORECASE
    )
    _FORBIDDEN_SUMMARY_TAG_RE = re.compile(
        r"\[/?(?:RECORDS_JSONL|QA_INDEX|CHAT_GEMS_INDEX)\]|`{3,}\s*jsonl\b",
        re.IGNORECASE,
    )
    _JSONL_RECORD_KEYS = frozenset({"kind", "topic_id", "gem_id", "story_slug"})

    @classmethod
    def register_hook(cls, hook_slug: str, callback: HookCallback) -> str:
        """Register an in-process POST /corpus-hook callback by validated slug."""
        norm_slug, err = SprintArchetypeValidator.normalize_post_batch_hook(
            hook_slug, "[CORPUS_HOOK]"
        )
        if err is not None or norm_slug is None:
            raise ValueError(err or f"Invalid post_batch_hook slug: {hook_slug!r}")
        if not callable(callback):
            raise ValueError("Corpus hook callback must be callable.")
        with cls._HOOK_LOCK:
            cls._CUSTOM_HOOKS[norm_slug] = callback
        return norm_slug

    @classmethod
    def clear_hooks(cls) -> None:
        """Clear all registered custom POST /corpus-hook callbacks."""
        with cls._HOOK_LOCK:
            cls._CUSTOM_HOOKS.clear()

    @classmethod
    def is_builtin_hook(cls, hook_slug: str) -> bool:
        """Return True when hook_slug names a built-in corpus hook."""
        return str(hook_slug or "").strip().lower() in cls.BUILTIN_HOOKS

    @classmethod
    def load_audiox_module(
        cls,
        paths: WorkspacePaths,
        audiox_loader: Optional[AudioxLoader] = None,
    ) -> Optional[Any]:
        """Lazily load optional sibling mxy.audio when installed in workspace."""
        if callable(audiox_loader):
            return audiox_loader(paths)
        audiox_lib = paths.projects_root / "audio" / "lib" / "python"
        if not audiox_lib.is_dir():
            return None
        common_lib = paths.projects_root / "core" / "lib" / "python"
        sys.path[:] = [
            p
            for p in sys.path
            if not (p.endswith("/audio/lib/python") and not Path(p).is_dir())
        ]
        for lib_dir in (common_lib, audiox_lib):
            if lib_dir.is_dir() and str(lib_dir) not in sys.path:
                sys.path.insert(0, str(lib_dir))
        expected_pkg = str(audiox_lib / "mxy" / "audio")
        cached = sys.modules.get("mxy.audio")
        if cached is not None:
            cached_file = str(getattr(cached, "__file__", "") or "")
            cached_paths = list(getattr(cached, "__path__", ()))
            if not (cached_file and Path(cached_file).is_file()) or (
                expected_pkg not in cached_paths
            ):
                for mod_key in [
                    k
                    for k in list(sys.modules.keys())
                    if k == "mxy.audio" or k.startswith("mxy.audio.")
                ]:
                    sys.modules.pop(mod_key, None)
                wmc_pkg = sys.modules.get("mxy")
                if wmc_pkg is not None and hasattr(wmc_pkg, "audio"):
                    delattr(wmc_pkg, "audio")
        try:
            from mxy import audio  # ChunkTranscriptPostHook, ConversationAssembler

            return audio
        except ImportError:
            return None

    @classmethod
    def _resolve_audiox_symbol(
        cls, audiox_mod: Optional[Any], subpkg: str, attr: str
    ) -> Optional[Any]:
        """Resolve an audiox hook class across top-level and subpackage modules."""
        if audiox_mod is None:
            return None
        direct = getattr(audiox_mod, attr, None)
        if direct is not None:
            return direct
        sub_obj = getattr(audiox_mod, subpkg, None)
        if sub_obj is not None:
            nested = getattr(sub_obj, attr, None)
            if nested is not None:
                return nested
        mod_name = str(getattr(audiox_mod, "__name__", "") or "")
        if mod_name and hasattr(audiox_mod, "__path__"):
            try:
                sub_mod = importlib.import_module(f"{mod_name}.{subpkg}")
                return getattr(sub_mod, attr, None)
            except (ImportError, AttributeError):
                return None
        return None

    @classmethod
    def verify_summary_zero_jsonl(
        cls, markdown_text: str, rel_label: str = "summary.md"
    ) -> Optional[str]:
        """Verify Layer-B summary.md is non-empty and free of JSONL or index blocks."""
        text = str(markdown_text or "")
        if not text.strip():
            return f"Layer-B {rel_label} is empty."
        tag_hit = cls._FORBIDDEN_SUMMARY_TAG_RE.search(text)
        if tag_hit is not None:
            token = tag_hit.group(0).strip()
            return f"Layer-B {rel_label} must contain zero JSONL blocks (found {token})."
        for line_no, raw_line in enumerate(text.splitlines(), 1):
            stripped = raw_line.strip()
            if not (stripped.startswith("{") and stripped.endswith("}")):
                continue
            try:
                parsed = json.loads(stripped)
            except ValueError:
                continue
            if isinstance(parsed, dict) and (set(parsed.keys()) & cls._JSONL_RECORD_KEYS):
                return (
                    f"Layer-B {rel_label} must contain zero JSONL records "
                    f"(found JSON object on line {line_no})."
                )
        return None

    @classmethod
    def _resolve_batch_targets(
        cls, paths: WorkspacePaths, body: Mapping[str, Any]
    ) -> Tuple[Optional[List[Tuple[str, Path]]], Optional[str]]:
        """Resolve validated workspace-relative batch target files from request body."""
        verified = body.get("verified_files")
        expected = body.get("expected_files")
        raw_list = (
            verified
            if isinstance(verified, list) and len(verified) > 0
            else (expected if isinstance(expected, list) else [])
        )
        resolved: List[Tuple[str, Path]] = []
        seen: set[str] = set()
        for item in raw_list:
            if not isinstance(item, str) or not item.strip():
                return None, "Batch file entries in /corpus-hook must be non-empty strings."
            target_p, err = paths.resolve_safe_file_target(item.strip())
            if err is not None or target_p is None:
                return None, err or f"Unsafe path in /corpus-hook: {item!r}"
            norm_rel = paths.format_rel(target_p)
            if norm_rel not in seen:
                seen.add(norm_rel)
                resolved.append((norm_rel, target_p))
        return resolved, None

    @classmethod
    def _stitch_chunk_parts_if_complete(
        cls, paths: WorkspacePaths, item_dir: Path, total_parts: int
    ) -> Tuple[Optional[str], int]:
        """Stitch part01..partNN Markdown chunks into transcript.md when complete."""
        if total_parts < 1 or not item_dir.is_dir():
            return None, 0
        by_idx: Dict[int, Path] = {}
        for child in sorted(item_dir.iterdir()):
            if not child.is_file():
                continue
            match = cls._PART_MD_RE.match(child.name)
            if match is None or int(match.group(2)) != total_parts:
                continue
            idx = int(match.group(1))
            if 1 <= idx <= total_parts and idx not in by_idx:
                by_idx[idx] = child
        if len(by_idx) < total_parts:
            return None, len(by_idx)
        segments: List[str] = []
        for idx in range(1, total_parts + 1):
            part_txt = by_idx[idx].read_text(encoding="utf-8", errors="replace").strip()
            if not part_txt:
                return None, len(by_idx) - 1
            segments.append(part_txt)
        out_path = item_dir / "transcript.md"
        stitched = "\n\n".join(segments) + "\n"
        workspace.AtomicFileWriter.writeTextAtomic(out_path, stitched)
        return paths.format_rel(out_path), total_parts

    @classmethod
    def _delegate_audiox_assembly(
        cls,
        paths: WorkspacePaths,
        audiox_mod: Optional[Any],
        item_dirs: Sequence[Path],
    ) -> List[str]:
        """Invoke optional mxy.audio ConversationAssembler across touched item_dirs."""
        assembler = cls._resolve_audiox_symbol(
            audiox_mod, "corpus", "ConversationAssembler"
        )
        if assembler is None:
            return []
        assemble_fn = getattr(assembler, "assembleItemDir", None) or getattr(
            assembler, "assemble_item_dir", None
        )
        if not callable(assemble_fn):
            return []
        written: List[str] = []
        for item_dir in item_dirs:
            if not item_dir.is_dir() or not (item_dir / "transcript.md").is_file():
                continue
            if not (
                (item_dir / "summary.md").is_file()
                or (item_dir / "details.md").is_file()
                or (item_dir / "analysis.md").is_file()
            ):
                continue
            conv_p = item_dir / "conversation.md"
            pre_sig = (
                (conv_p.stat().st_mtime_ns, conv_p.stat().st_size)
                if conv_p.is_file()
                else None
            )
            try:
                assemble_fn(item_dir)
            except (OSError, ValueError):
                continue
            if conv_p.is_file():
                post_sig = (conv_p.stat().st_mtime_ns, conv_p.stat().st_size)
                rel_conv = paths.format_rel(conv_p)
                if (pre_sig is None or post_sig != pre_sig) and rel_conv not in written:
                    written.append(rel_conv)
        return written

    @classmethod
    def run_transcribe_chunk(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        audiox_loader: Optional[AudioxLoader] = None,
    ) -> Dict[str, Any]:
        """Validate chunk transcripts, delegate to audiox, and stitch complete parts."""
        targets, err = cls._resolve_batch_targets(paths, body)
        if err is not None or targets is None:
            return {
                "ok": False,
                "status_code": 422,
                "sprint_update": None,
                "written_files": [],
                "detail": err or "Invalid batch paths.",
            }
        audiox_mod = cls.load_audiox_module(paths, audiox_loader=audiox_loader)
        chunk_hook = cls._resolve_audiox_symbol(
            audiox_mod, "chunk", "ChunkTranscriptPostHook"
        )
        if chunk_hook is not None:
            return chunk_hook.runHook(
                paths.projects_root, body, resolved_targets=targets
            )
        md_targets = [(rel, tp) for rel, tp in targets if tp.suffix.lower() == ".md"]
        written: List[str] = []
        part_groups: Dict[Path, int] = {}
        item_dirs: List[Path] = []
        for rel, tp in md_targets:
            if not tp.is_file() or not tp.read_text(encoding="utf-8", errors="replace").strip():
                return {
                    "ok": False,
                    "status_code": 422,
                    "sprint_update": None,
                    "written_files": [],
                    "detail": f"Missing or empty transcript chunk: {rel}",
                }
            if tp.parent not in item_dirs:
                item_dirs.append(tp.parent)
            match = cls._PART_MD_RE.match(tp.name)
            if match is not None:
                part_groups[tp.parent] = int(match.group(2))
        ready_notes: List[str] = []
        for item_dir, total in part_groups.items():
            stitched_rel, found_cnt = cls._stitch_chunk_parts_if_complete(paths, item_dir, total)
            if stitched_rel and stitched_rel not in written:
                written.append(stitched_rel)
                ready_notes.append(f"stitched {stitched_rel} ({total}/{total} parts)")
            else:
                ready_notes.append(f"{item_dir.name} ({found_cnt}/{total} parts)")
        for rel_conv in cls._delegate_audiox_assembly(paths, audiox_mod, item_dirs):
            if rel_conv not in written:
                written.append(rel_conv)
        note = "; ".join(ready_notes) if ready_notes else f"verified {len(md_targets)} transcript file(s)"
        return {
            "ok": True,
            "sprint_update": None,
            "written_files": written,
            "detail": f"transcribe_chunk ok: {note}.",
        }

    @classmethod
    def run_corpus_layer_a(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        audiox_loader: Optional[AudioxLoader] = None,
    ) -> Dict[str, Any]:
        """Validate Layer-A forensic artifacts and delegate sanitization to audiox."""
        targets, err = cls._resolve_batch_targets(paths, body)
        if err is not None or targets is None:
            return {
                "ok": False,
                "status_code": 422,
                "sprint_update": None,
                "written_files": [],
                "detail": err or "Invalid batch paths.",
            }
        audiox_mod = cls.load_audiox_module(paths, audiox_loader=audiox_loader)
        layer_hook = cls._resolve_audiox_symbol(
            audiox_mod, "corpus", "CorpusLayerPostHook"
        )
        if layer_hook is not None:
            return layer_hook.runLayerAHook(
                paths.projects_root, body, resolved_targets=targets
            )
        md_targets = [(rel, tp) for rel, tp in targets if tp.suffix.lower() == ".md"]
        item_dirs: List[Path] = []
        for rel, tp in md_targets:
            if not tp.is_file() or not tp.read_text(encoding="utf-8", errors="replace").strip():
                return {
                    "ok": False,
                    "status_code": 422,
                    "sprint_update": None,
                    "written_files": [],
                    "detail": f"Missing or empty Layer-A artifact: {rel}",
                }
            if tp.parent not in item_dirs:
                item_dirs.append(tp.parent)
        written = cls._delegate_audiox_assembly(paths, audiox_mod, item_dirs)
        return {
            "ok": True,
            "sprint_update": None,
            "written_files": written,
            "detail": f"corpus_layer_a verified {len(md_targets)} artifact(s).",
        }

    @classmethod
    def run_corpus_layer_b(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        audiox_loader: Optional[AudioxLoader] = None,
    ) -> Dict[str, Any]:
        """Verify Layer-B zero-JSONL summary.md and compile 5-file conversation views."""
        targets, err = cls._resolve_batch_targets(paths, body)
        if err is not None or targets is None:
            return {
                "ok": False,
                "status_code": 422,
                "sprint_update": None,
                "written_files": [],
                "detail": err or "Invalid batch paths.",
            }
        audiox_mod = cls.load_audiox_module(paths, audiox_loader=audiox_loader)
        layer_hook = cls._resolve_audiox_symbol(
            audiox_mod, "corpus", "CorpusLayerPostHook"
        )
        if layer_hook is not None:
            return layer_hook.runLayerBHook(
                paths.projects_root, body, resolved_targets=targets
            )
        md_targets = [(rel, tp) for rel, tp in targets if tp.suffix.lower() == ".md"]
        item_dirs: List[Path] = []
        summary_paths: List[Tuple[str, Path]] = []
        seen_summaries: set[Path] = set()
        for rel, tp in md_targets:
            if not tp.is_file() or not tp.read_text(encoding="utf-8", errors="replace").strip():
                return {
                    "ok": False,
                    "status_code": 422,
                    "sprint_update": None,
                    "written_files": [],
                    "detail": f"Missing or empty Layer-B artifact: {rel}",
                }
            if tp.parent not in item_dirs:
                item_dirs.append(tp.parent)
            if tp.name.lower() == "summary.md" and tp not in seen_summaries:
                seen_summaries.add(tp)
                summary_paths.append((rel, tp))
        for item_dir in item_dirs:
            sib_sum = item_dir / "summary.md"
            if sib_sum.is_file() and sib_sum not in seen_summaries:
                seen_summaries.add(sib_sum)
                summary_paths.append((paths.format_rel(sib_sum), sib_sum))
        for sum_rel, sum_p in summary_paths:
            z_err = cls.verify_summary_zero_jsonl(
                sum_p.read_text(encoding="utf-8", errors="replace"), rel_label=sum_rel
            )
            if z_err is not None:
                return {
                    "ok": False,
                    "status_code": 422,
                    "sprint_update": None,
                    "written_files": [],
                    "detail": z_err,
                }
        written = cls._delegate_audiox_assembly(paths, audiox_mod, item_dirs)
        return {
            "ok": True,
            "sprint_update": None,
            "written_files": written,
            "detail": f"corpus_layer_b verified {len(summary_paths)} summary file(s) with zero JSONL.",
        }

    @classmethod
    def _normalize_hook_update(
        cls,
        paths: WorkspacePaths,
        raw_upd: Any,
        target_ledger: Optional[Mapping[str, Any]],
        body: Mapping[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Normalize and validate an optional sprint_update/s_update dict from a hook."""
        eff_kind = str(
            (target_ledger.get("kind") if target_ledger else body.get("kind")) or ""
        ).strip().lower()
        def_hk = (
            (str(target_ledger.get("post_batch_hook") or "").strip() or None)
            if target_ledger
            else None
        )
        prep = dict(raw_upd) if isinstance(raw_upd, Mapping) else None
        if prep is not None:
            for key in ("batches", "insert_batches"):
                if isinstance(prep.get(key), list):
                    prep[key] = [
                        {
                            **dict(b),
                            "run_tests": (eff_kind != "corpus") if b.get("run_tests") is None else b.get("run_tests"),
                            **({"post_batch_hook": def_hk} if def_hk and b.get("post_batch_hook") is None else {}),
                        }
                        if isinstance(b, Mapping)
                        else b
                        for b in prep[key]
                    ]
        upd_txt = json.dumps(prep) if prep is not None else str(raw_upd)
        return CaptureDirectiveValidator.validate_sprint_update(paths, CodeValidator(), upd_txt)

    @classmethod
    def _finalize_hook_result(
        cls,
        paths: WorkspacePaths,
        hook: str,
        raw_res: Mapping[str, Any],
        body: Mapping[str, Any],
        bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate hook output, sync SprintStateLedger mutations, and format reply."""
        ok_flag = bool(raw_res.get("ok", True))
        detail = str(raw_res.get("detail") or "").strip()
        raw_written = raw_res.get("written_files")
        if raw_written is not None and not isinstance(raw_written, list):
            msg = "'written_files' from corpus hook must be a list of paths."
            return 422, {"ok": False, "hook": hook, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
        norm_written: List[str] = []
        for item in raw_written or []:
            tp, p_err = (
                paths.resolve_safe_file_target(item.strip())
                if isinstance(item, str) and item.strip()
                else (None, "Corpus hook written_files entries must be strings.")
            )
            if p_err is not None or tp is None:
                msg = p_err or f"Unsafe path in written_files: {item!r}"
                return 422, {"ok": False, "hook": hook, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
            rel = paths.format_rel(tp)
            if rel not in norm_written:
                norm_written.append(rel)
        factory = getattr(bridge_cls, "_make_sprint_ledger", None)
        mgr = factory(paths) if callable(factory) else SprintStateLedger(paths)
        sid = str(body.get("sprint_id") or body.get("sprintId") or "").strip() or None
        sess = str(body.get("session_id") or body.get("sessionId") or "").strip() or None
        tab = body.get("tab_id") if body.get("tab_id") is not None else body.get("tabId")
        scope = str(body.get("chat_scope") or body.get("chatScope") or "").strip() or None
        raw_upd = raw_res.get("sprint_update") if raw_res.get("sprint_update") is not None else raw_res.get("s_update")
        target = (
            mgr.resolve_active_ledger(sprint_id=sid, session_id=sess, tab_id=tab, chat_scope=scope)
            if (raw_upd is not None or norm_written)
            else None
        )
        val_upd: Optional[Dict[str, Any]] = None
        if raw_upd is not None:
            val_upd, u_err = cls._normalize_hook_update(paths, raw_upd, target, body)
            if u_err is not None or val_upd is None:
                msg = u_err or "Invalid sprint_update returned by corpus hook."
                return 422, {"ok": False, "hook": hook, "sprint_update": None, "s_update": None, "written_files": norm_written, "detail": msg, "error": msg}
        if not ok_flag:
            code = int(raw_res.get("status_code") or 422)
            return code, {"ok": False, "hook": hook, "handled": True, "sprint_update": val_upd, "s_update": val_upd, "written_files": norm_written, "detail": detail, "error": detail or "Corpus hook failed."}
        updated_ledger = None
        if val_upd is not None or norm_written:
            safe_sid = mgr.sanitize_sprint_id(sid) if sid else None
            if target is None and safe_sid and mgr.load_ledger(safe_sid) is not None:
                msg = f"Cross-chat or terminal corpus-hook ledger mutation refused for {sid!r}."
                return 409, {"ok": False, "hook": hook, "sprint_update": None, "s_update": None, "written_files": norm_written, "detail": msg, "error": msg}
            if target is not None:
                updated_ledger = mgr.record_external_writes(
                    norm_written, source_label=f"corpus-hook:{hook}", session_id=sess,
                    sprint_updates=[val_upd] if val_upd is not None else None,
                    sprint_id=target["sprint_id"], tab_id=tab, chat_scope=scope,
                )
        out: Dict[str, Any] = {"ok": True, "hook": hook, "handled": True, "sprint_update": val_upd, "s_update": val_upd, "written_files": norm_written, "detail": detail}
        if updated_ledger is not None:
            out["ledger"] = updated_ledger
        return 200, out

    @classmethod
    def execute_hook(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        bridge_cls: Any = None,
        audiox_loader: Optional[AudioxLoader] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch POST /corpus-hook across custom plugins and built-in corpus hooks."""
        if not isinstance(body, Mapping):
            msg = "POST /corpus-hook payload must be a JSON object."
            return 400, {"ok": False, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
        raw_hook = body.get("hook") if body.get("hook") is not None else body.get("post_batch_hook")
        if raw_hook is None:
            msg = "POST /corpus-hook requires 'hook' or 'post_batch_hook' matching [a-z][a-z0-9_]{1,31}."
            return 400, {"ok": False, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
        hook, h_err = SprintArchetypeValidator.normalize_post_batch_hook(raw_hook, "/corpus-hook")
        if h_err is not None or hook is None:
            msg = h_err or "Invalid post_batch_hook slug."
            return 400, {"ok": False, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
        with cls._HOOK_LOCK:
            plugin = cls._CUSTOM_HOOKS.get(hook)
        if plugin is None and bridge_cls is not None:
            ext_map = getattr(bridge_cls, "_CORPUS_HOOKS", None)
            plugin = ext_map.get(hook) if isinstance(ext_map, Mapping) else None
        try:
            if plugin is not None:
                raw_res = plugin(paths, dict(body))
            elif hook == cls.HOOK_TRANSCRIBE_CHUNK:
                raw_res = cls.run_transcribe_chunk(paths, body, audiox_loader=audiox_loader)
            elif hook == cls.HOOK_CORPUS_LAYER_A:
                raw_res = cls.run_corpus_layer_a(paths, body, audiox_loader=audiox_loader)
            elif hook == cls.HOOK_CORPUS_LAYER_B:
                raw_res = cls.run_corpus_layer_b(paths, body, audiox_loader=audiox_loader)
            else:
                return 200, {
                    "ok": True, "hook": hook, "handled": False,
                    "sprint_update": None, "s_update": None, "written_files": [],
                    "detail": f"No custom plugin registered for '{hook}'; pass-through ok.",
                }
        except Exception as exc:
            msg = f"Corpus hook '{hook}' raised {type(exc).__name__}: {exc}"
            return 500, {"ok": False, "hook": hook, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
        if not isinstance(raw_res, Mapping):
            msg = f"Corpus hook '{hook}' must return a dict."
            return 500, {"ok": False, "hook": hook, "sprint_update": None, "s_update": None, "written_files": [], "detail": msg, "error": msg}
        return cls._finalize_hook_result(paths, hook, raw_res, body, bridge_cls=bridge_cls)
