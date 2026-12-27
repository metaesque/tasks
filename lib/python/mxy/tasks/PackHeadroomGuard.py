"""OO-HEADROOM header stamper and 240 KB / 300 KB POST /pack size guard."""

import ast
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .KvPadBuilder import KvPadBuilder
from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspacePaths import WorkspacePaths
from .WorkspaceTreeScanner import WorkspaceTreeScanner


class PackHeadroomGuard:
    """Stamps [OO-HEADROOM] code headers and computes /pack size guard metadata."""

    MAX_OO_LINES = 750
    DANGER_ZONE_LINES = 680
    DEFAULT_DANGER_TOP_METHODS = 8
    _JS_FALLBACK_FN_RE = re.compile(
        r"^[ \t]*(?:export[ \t]+)?(?:async[ \t]+)?function[ \t]+([A-Za-z_$][\w$]*)[ \t]*\("
        r"|^[ \t]{2,4}(?:static[ \t]+)?(?:async[ \t]+)?([A-Za-z_$][\w$]*)[ \t]*\(",
        re.MULTILINE,
    )
    _JS_CONTROL_KEYWORDS = frozenset(
        {"if", "for", "while", "switch", "catch", "return"}
    )
    CONTINUATION_CAP_BYTES = 245_760
    INVENTORY_DROP_THRESHOLD_BYTES = 184_320
    TURN1_ROLLBACK_GUARD_BYTES = 307_200
    BYTES_PER_TOKEN_ESTIMATE = 4
    CODE_HEADROOM_EXTS = (".py", ".js", ".mjs", ".cjs")
    PACK_FILE_BANNER_RE = re.compile(
        r"^(={40,}\nFILE:\s+)(\S+)(\s+\()([\d,]+)"
        r"(\s+lines,\s+[\d,]+\s+bytes\))([ \t]*\n={40,})$",
        re.MULTILINE,
    )

    @classmethod
    def supports_headroom_header(cls, path_or_rel: Path | str) -> bool:
        """Return True when path_or_rel has a .py, .js, .mjs, or .cjs suffix."""
        base = str(path_or_rel or "").split("#", 1)[0].strip().lower()
        return base.endswith(cls.CODE_HEADROOM_EXTS)

    @staticmethod
    def count_text_lines(text: str) -> int:
        """Count LF-normalized physical lines in text, returning 0 when empty."""
        norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        if not norm:
            return 0
        return norm.count("\n") + (0 if norm.endswith("\n") else 1)

    @classmethod
    def format_headroom_tag(
        cls, current_lines: int, max_lines: int = MAX_OO_LINES
    ) -> str:
        """Format [OO-HEADROOM: current / 750L (...)] tag for current_lines."""
        cur = max(0, int(current_lines))
        cap = max(1, int(max_lines))
        if cur >= cap:
            return (
                f"[OO-HEADROOM: {cur} / {cap}L "
                "(+0 max net lines -- FROZEN MONOLITH)]"
            )
        return f"[OO-HEADROOM: {cur} / {cap}L (+{cap - cur} max net lines)]"

    @classmethod
    def format_path_headroom_tag(
        cls,
        path_or_rel: Path | str,
        current_lines: int,
        max_lines: int = MAX_OO_LINES,
    ) -> Optional[str]:
        """Return [OO-HEADROOM: ...] for supported code paths, else None."""
        if not cls.supports_headroom_header(path_or_rel):
            return None
        return cls.format_headroom_tag(current_lines, max_lines=max_lines)

    @staticmethod
    def _extract_py_method_lines(norm_text: str) -> List[Tuple[str, int]]:
        """Extract (symbol, line_count) spans from Python AST classes and defs."""
        try:
            tree = ast.parse(norm_text)
        except SyntaxError:
            return []
        counts: List[Tuple[str, int]] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        end_ln = int(getattr(item, "end_lineno", item.lineno) or item.lineno)
                        span = max(1, end_ln - int(item.lineno) + 1)
                        counts.append((f"{node.name}.{item.name}", span))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end_ln = int(getattr(node, "end_lineno", node.lineno) or node.lineno)
                span = max(1, end_ln - int(node.lineno) + 1)
                counts.append((node.name, span))
        counts.sort(key=lambda item: (-item[1], item[0]))
        return counts

    @classmethod
    def _extract_js_method_lines(
        cls, norm_text: str, suffix: str
    ) -> List[Tuple[str, int]]:
        """Extract (symbol, line_count) spans from JS classes and functions."""
        spans, err = SymbolPatchApplier.index_symbols(
            norm_text, suffix, include_call_spans=False
        )
        counts: List[Tuple[str, int]] = []
        if err is None and spans:
            seen: Set[str] = set()
            for sp in spans:
                if sp.kind not in ("method", "function") or sp.symbol in seen:
                    continue
                seen.add(sp.symbol)
                span = max(1, int(sp.end_line) - int(sp.start_line) + 1)
                counts.append((str(sp.symbol), span))
        if not counts:
            lines = norm_text.splitlines()
            starts: List[Tuple[str, int]] = []
            for m_fn in cls._JS_FALLBACK_FN_RE.finditer(norm_text):
                nm = m_fn.group(1) or m_fn.group(2) or ""
                if nm and nm not in cls._JS_CONTROL_KEYWORDS:
                    ln_no = norm_text.count("\n", 0, m_fn.start()) + 1
                    starts.append((nm, ln_no))
            for idx, (nm, s_ln) in enumerate(starts):
                next_ln = starts[idx + 1][1] - 1 if idx + 1 < len(starts) else len(lines)
                counts.append((nm, max(1, next_ln - s_ln + 1)))
        counts.sort(key=lambda item: (-item[1], item[0]))
        return counts

    @classmethod
    def extract_method_line_counts(
        cls, path_or_rel: Path | str, source_text: str
    ) -> List[Tuple[str, int]]:
        """Return descending (symbol, line_count) method spans for code files."""
        clean = str(path_or_rel or "").split("#", 1)[0].strip()
        if not cls.supports_headroom_header(clean) or not source_text:
            return []
        norm = str(source_text).replace("\r\n", "\n").replace("\r", "\n")
        suffix = Path(clean).suffix.lower()
        if suffix == ".py":
            return cls._extract_py_method_lines(norm)
        return cls._extract_js_method_lines(norm, suffix)

    @classmethod
    def format_danger_zone_banner(
        cls,
        path_or_rel: Path | str,
        source_text: str,
        current_lines: Optional[int] = None,
        max_lines: int = MAX_OO_LINES,
        danger_lines: int = DANGER_ZONE_LINES,
        top_n: int = DEFAULT_DANGER_TOP_METHODS,
    ) -> Optional[str]:
        """Format zero-backtick >=680L danger banner with per-method line counts."""
        clean = str(path_or_rel or "").split("#", 1)[0].strip().replace("`", "")
        if not cls.supports_headroom_header(clean):
            return None
        cur = (
            cls.count_text_lines(source_text)
            if current_lines is None
            else max(0, int(current_lines))
        )
        thresh = max(1, int(danger_lines))
        if cur < thresh:
            return None
        cap = max(1, int(max_lines))
        methods = cls.extract_method_line_counts(clean, source_text)
        limit = max(1, int(top_n))
        shown = [f"{sym.replace('`', '')} ({ln}L)" for sym, ln in methods[:limit]]
        if len(methods) > limit:
            shown.append(f"+{len(methods) - limit} more")
        m_summary = ", ".join(shown) if shown else "none indexed"
        if cur >= cap:
            banner = (
                f"[OO-DANGER-ZONE: {clean} is {cur}/{cap}L -- FROZEN MONOLITH "
                f"(+0 max net lines); extract a collaborator module (0 net growth) "
                f"| methods: {m_summary}]"
            )
        else:
            banner = (
                f"[OO-DANGER-ZONE: {clean} is {cur}/{cap}L (+{cap - cur}L headroom, "
                f">={thresh}L danger zone); delegate new logic to a collaborator "
                f"class | methods: {m_summary}]"
            )
        return banner.replace("`", "")

    @classmethod
    def append_danger_zone_section(
        cls,
        section_text: str,
        path_or_rel: Path | str,
        source_text: str,
        current_lines: Optional[int] = None,
        max_lines: int = MAX_OO_LINES,
        danger_lines: int = DANGER_ZONE_LINES,
    ) -> str:
        """Append >=680L danger-zone method line banner to a read section safely."""
        if not section_text:
            return section_text
        banner = cls.format_danger_zone_banner(
            path_or_rel,
            source_text,
            current_lines=current_lines,
            max_lines=max_lines,
            danger_lines=danger_lines,
        )
        if not banner or banner in section_text:
            return section_text
        trailing_nl = "\n" if section_text.endswith("\n") else ""
        return f"{section_text.rstrip()}\n{banner}{trailing_nl}"

    @classmethod
    def _stamp_manifest_comment_fallback(
        cls, raw_pack_text: str, max_lines: int
    ) -> str:
        """Insert # OO-Headroom comment rows above first pack banner as fallback."""
        notes = []
        for match in cls.PACK_FILE_BANNER_RE.finditer(raw_pack_text):
            rel_p = match.group(2)
            if not cls.supports_headroom_header(rel_p):
                continue
            cur = int(match.group(4).replace(",", ""))
            tag = cls.format_headroom_tag(cur, max_lines=max_lines)
            notes.append(f"# OO-Headroom : {rel_p} {tag}")
        if not notes:
            return raw_pack_text
        first_banner = raw_pack_text.find("\n" + ("=" * 40))
        if first_banner < 0:
            return raw_pack_text
        block = "\n" + "\n".join(notes)
        return raw_pack_text[:first_banner] + block + raw_pack_text[first_banner:]

    @classmethod
    def stamp_pack_headers(
        cls, raw_pack_text: str, max_lines: int = MAX_OO_LINES
    ) -> str:
        """Stamp [OO-HEADROOM] onto .py/.js/.mjs/.cjs pack banners safely."""
        if not raw_pack_text or "[OO-HEADROOM:" in raw_pack_text:
            return raw_pack_text

        def _replace_banner(match: re.Match[str]) -> str:
            rel_p = match.group(2)
            if not cls.supports_headroom_header(rel_p):
                return match.group(0)
            cur = int(match.group(4).replace(",", ""))
            tag = cls.format_headroom_tag(cur, max_lines=max_lines)
            return (
                f"{match.group(1)}{rel_p}{match.group(3)}"
                f"{match.group(4)}{match.group(5)} {tag}{match.group(6)}"
            )

        stamped = cls.PACK_FILE_BANNER_RE.sub(_replace_banner, raw_pack_text)
        if stamped == raw_pack_text:
            return raw_pack_text
        baseline = WorkspaceTreeScanner.unwrap_metaclaw_bundle(raw_pack_text)
        if baseline is None:
            return stamped
        if WorkspaceTreeScanner.unwrap_metaclaw_bundle(stamped) == baseline:
            return stamped
        fallback = cls._stamp_manifest_comment_fallback(raw_pack_text, max_lines)
        if WorkspaceTreeScanner.unwrap_metaclaw_bundle(fallback) == baseline:
            return fallback
        return raw_pack_text

    @classmethod
    def estimate_tokens(cls, byte_count: int) -> int:
        """Estimate Gemini token count from UTF-8 byte_count (~4 bytes/token)."""
        clean = max(0, int(byte_count or 0))
        if clean == 0:
            return 0
        div = cls.BYTES_PER_TOKEN_ESTIMATE
        return max(1, (clean + div - 1) // div)

    @classmethod
    def _classify_prune_item(
        cls,
        idx: int,
        norm_rel: str,
        target_p: Path,
        active_set: Set[str],
    ) -> Dict[str, Any]:
        """Classify a resolved pack entry with st_size, protection, and drop rank."""
        clean = str(norm_rel or "").strip().replace("\\", "/").lstrip("./").lstrip("/")
        parts = clean.split("/")
        is_mirror = (
            len(parts) >= 5
            and parts[0].lower() != "core"
            and parts[1:5] == ["lib", "javascript", "mxy", "core"]
        )
        is_proj_doc = len(parts) == 3 and parts[1] == "docs"
        leaf = parts[2] if is_proj_doc else ""
        is_proj_agents = is_proj_doc and leaf == "AGENTS.md"
        is_proj_iface = is_proj_doc and leaf == "INTERFACE.md"
        is_proj_inv = is_proj_doc and leaf == "INVENTORY.md"
        is_bundle = clean.endswith(
            ("_bundle.txt", "_bundle_all.txt", "_data_bundle.txt")
        )
        is_gov = (
            clean
            in (
                "AGENTS.md",
                "Makefile",
                "WORKSPACE_INTERFACE.md",
                "WORKSPACE_INVENTORY.md",
            )
            or clean.startswith("config/prompts/profiles/")
            or (
                is_proj_doc
                and leaf
                in (
                    "AGENTS.md",
                    "INTERFACE.md",
                    "INVENTORY.md",
                    "DESIGN.md",
                    "DECISIONS.md",
                )
            )
        )
        protected = not is_mirror and (
            clean == "AGENTS.md"
            or clean.startswith("config/prompts/profiles/")
            or is_proj_agents
            or clean in active_set
        )
        if is_mirror:
            rank = 0
        elif is_bundle:
            rank = 1
        elif not is_gov:
            rank = 2
        elif clean == "WORKSPACE_INVENTORY.md":
            rank = 3
        elif clean == "WORKSPACE_INTERFACE.md":
            rank = 4
        elif is_proj_inv or (is_proj_doc and leaf in ("DESIGN.md", "DECISIONS.md")):
            rank = 5
        else:
            rank = 6
        try:
            st_bytes = max(0, int(target_p.stat().st_size))
        except OSError:
            st_bytes = 0
        return {
            "idx": idx,
            "orig_rel": norm_rel,
            "norm": clean,
            "path": target_p,
            "proj": parts[0] if len(parts) >= 2 else "",
            "bytes": st_bytes,
            "is_mirror": is_mirror,
            "is_proj_iface": is_proj_iface,
            "is_proj_inv": is_proj_inv,
            "protected": protected,
            "rank": rank,
            "dropped": False,
        }

    @classmethod
    def prune_seed_or_handoff_items(
        cls,
        resolved_items: Sequence[Tuple[str, Path]],
        active_files: Optional[Sequence[str]] = None,
        max_bytes: int = CONTINUATION_CAP_BYTES,
        inventory_drop_bytes: int = INVENTORY_DROP_THRESHOLD_BYTES,
        reserve_pack_overhead: bool = False,
    ) -> Tuple[List[Tuple[str, Path]], List[str]]:
        """Deduplicate root/inventory routers and trim seed or handoff items <=240 KB."""
        if len(resolved_items) <= 1:
            return list(resolved_items), []
        active_set = {
            str(p or "").strip().replace("\\", "/").lstrip("./").lstrip("/")
            for p in (active_files or ())
            if str(p or "").strip()
        }
        entries = [
            cls._classify_prune_item(idx, rel, tp, active_set)
            for idx, (rel, tp) in enumerate(resolved_items)
        ]
        kept_count = len(entries)

        def _drop(entry: Dict[str, Any]) -> None:
            nonlocal kept_count
            if not entry["dropped"] and kept_count > 1:
                entry["dropped"] = True
                kept_count -= 1

        for entry in entries:
            if entry["is_mirror"]:
                _drop(entry)

        has_proj_iface = any(
            e["is_proj_iface"] and not e["dropped"] for e in entries
        )
        if has_proj_iface:
            for entry in entries:
                if (
                    not entry["protected"]
                    and entry["norm"]
                    in ("WORKSPACE_INTERFACE.md", "WORKSPACE_INVENTORY.md")
                ):
                    _drop(entry)

        cur_bytes = sum(e["bytes"] for e in entries if not e["dropped"])
        inv_cap = max(0, int(inventory_drop_bytes))
        if inv_cap > 0 and cur_bytes > inv_cap:
            kept_norms = {e["norm"] for e in entries if not e["dropped"]}
            paired_invs = [
                e
                for e in entries
                if not e["dropped"]
                and not e["protected"]
                and (
                    (
                        e["norm"] == "WORKSPACE_INVENTORY.md"
                        and "WORKSPACE_INTERFACE.md" in kept_norms
                    )
                    or (
                        e["is_proj_inv"]
                        and f"{e['proj']}/docs/INTERFACE.md" in kept_norms
                    )
                )
            ]
            paired_invs.sort(key=lambda e: (-e["bytes"], -e["idx"]))
            for inv_entry in paired_invs:
                if cur_bytes <= inv_cap or kept_count <= 1:
                    break
                _drop(inv_entry)
                if inv_entry["dropped"]:
                    cur_bytes = max(0, cur_bytes - inv_entry["bytes"])

        framing = (1200 + 220 * len(entries)) if reserve_pack_overhead else 0
        eff_cap = max(1, int(max_bytes) - framing) if int(max_bytes) > 0 else 0
        if eff_cap > 0 and cur_bytes > eff_cap:
            droppable = [
                e for e in entries if not e["dropped"] and not e["protected"]
            ]
            droppable.sort(key=lambda e: (e["rank"], -e["bytes"], -e["idx"]))
            for cand in droppable:
                if cur_bytes <= eff_cap or kept_count <= 1:
                    break
                _drop(cand)
                if cand["dropped"]:
                    cur_bytes = max(0, cur_bytes - cand["bytes"])

        kept_items = [
            (e["orig_rel"], e["path"]) for e in entries if not e["dropped"]
        ]
        pruned_rels = [e["orig_rel"] for e in entries if e["dropped"]]
        return kept_items, pruned_rels

    @classmethod
    def compute_pack_guard_metadata(
        cls,
        resolved_items: Sequence[Tuple[str, Path]],
        file_specs: Sequence[Mapping[str, Any]],
        continuation_cap_bytes: int = CONTINUATION_CAP_BYTES,
        rollback_guard_bytes: int = TURN1_ROLLBACK_GUARD_BYTES,
    ) -> Dict[str, Any]:
        """Compute POST /pack byte/token caps, constituent_bytes, and 300 KB warning."""
        constituent_bytes: Dict[str, int] = {}
        for norm_rel, target_p in resolved_items:
            try:
                constituent_bytes[norm_rel] = max(0, int(target_p.stat().st_size))
            except OSError:
                constituent_bytes[norm_rel] = 0
        for spec in file_specs:
            for mf in spec.get("manifest_files") or ():
                if not isinstance(mf, Mapping):
                    continue
                mf_rel = str(mf.get("rel_path") or "").strip()
                if mf_rel and mf_rel not in constituent_bytes:
                    constituent_bytes[mf_rel] = max(0, int(mf.get("bytes") or 0))

        total_pack_bytes = sum(
            max(0, int(s.get("bytes") or s.get("size_bytes") or 0))
            for s in file_specs
        )
        est_tokens = cls.estimate_tokens(total_pack_bytes)
        cont_cap = int(continuation_cap_bytes)
        rb_cap = int(rollback_guard_bytes)
        over_cont = total_pack_bytes > cont_cap
        over_rb = total_pack_bytes > rb_cap
        warning: Optional[str] = None
        if over_rb:
            warning = (
                f"Turn-1 pack size ({total_pack_bytes:,} B / ~{est_tokens:,} tok) "
                f"exceeds the 300 KB ({rb_cap:,} B) pre-mount rollback guard; "
                "prune DONE-batch or optional bulk files below "
                f"240 KB ({cont_cap:,} B)."
            )
        return {
            "total_pack_bytes": total_pack_bytes,
            "estimated_pack_tokens": est_tokens,
            "continuation_cap_bytes": cont_cap,
            "turn1_rollback_guard_bytes": rb_cap,
            "over_continuation_cap": over_cont,
            "over_turn1_rollback_guard": over_rb,
            "rollback_warning": warning,
            "constituent_bytes": constituent_bytes,
        }

    @classmethod
    def build_packed_text_spec(
        cls,
        paths: WorkspacePaths,
        text_items: Sequence[Tuple[str, Path]],
        safe_pack_name: str,
        to_safe_name_fn: Callable[[str], str],
        bridge_cls: Any = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
        """Build a METACLAW text pack with [OO-HEADROOM] banners and EOF KV pad."""
        raw_packs = paths.packs_dir
        packs_dir: Path = raw_packs() if callable(raw_packs) else raw_packs
        packs_dir.mkdir(parents=True, exist_ok=True)
        out_pack_abs = (packs_dir / safe_pack_name).resolve()
        try:
            packed_count, _bytes, written_pack = WorkspaceTreeScanner.pack_files(
                paths.projects_root,
                [rel for rel, _ in text_items],
                out_pack_abs,
                ignore_missing=False,
            )
        except (FileNotFoundError, OSError) as pack_exc:
            return None, None, str(pack_exc)

        raw_pack = written_pack.read_text(encoding="utf-8", errors="replace")
        stamped_pack = cls.stamp_pack_headers(raw_pack)
        pack_content, file_pad = KvPadBuilder.append_eof_pad_to_text(
            stamped_pack, file_id=1, file_name=written_pack.name
        )
        written_pack.write_text(pack_content, encoding="utf-8")
        pack_st = written_pack.stat()
        pack_sha12 = BridgeWorkspaceCatalog.compute_sha12_text(pack_content)
        pack_manifest = BridgeWorkspaceCatalog.parse_bundle_manifest_entries(
            pack_content, paths=paths, bridge_cls=bridge_cls
        )
        pack_rel = paths.format_rel(written_pack)
        is_md = written_pack.suffix.lower() == ".md"
        spec: Dict[str, Any] = {
            "name": written_pack.name,
            "uploadName": written_pack.name,
            "safeName": to_safe_name_fn(written_pack.name),
            "orig_name": written_pack.name,
            "rel_path": pack_rel,
            "localPath": str(written_pack.resolve()),
            "bytes": len(pack_content.encode("utf-8")),
            "mtime": round(pack_st.st_mtime, 3),
            "sha256_12": pack_sha12,
            "encoding": "utf-8",
            "mimeType": "text/markdown" if is_md else "text/plain",
            "content": pack_content,
            "manifest_files": pack_manifest,
            "packed_constituent_count": packed_count,
            "file_pad": file_pad,
            "isActualUpload": True,
        }
        return spec, pack_rel, None
