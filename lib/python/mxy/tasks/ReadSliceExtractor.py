"""Line-range, #Symbol, and Markdown #Section slice extractor for /read-files."""

import re
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .OoHeadroomTrailerFormatter import OoHeadroomTrailerFormatter
from .PackHeadroomGuard import PackHeadroomGuard
from .PatchFormatRegistry import PatchFormatRegistry
from .ProjectBundler import ProjectBundler
from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspacePaths import WorkspacePaths


class ReadSliceExtractor:
    """Parses [READ] slice specs and extracts full, line-range, symbol, or section slices."""

    LINE_RANGE_SPEC_RE = re.compile(r"^L(\d+)-L?(\d+)$", re.IGNORECASE)
    MALFORMED_LINE_RANGE_RE = re.compile(r"^L\d+-\S*$", re.IGNORECASE)
    BINARY_READ_EXTS = frozenset(
        {
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".pdf",
            ".zip", ".gz", ".tar", ".tgz", ".bz2", ".xz", ".7z", ".rar",
            ".mp3", ".m4a", ".wav", ".ogg", ".flac", ".mp4", ".mov", ".webm", ".avi",
            ".wasm", ".pyc", ".pyo", ".so", ".dylib", ".dll", ".exe", ".bin", ".whl",
            ".sqlite", ".sqlite3", ".db", ".woff", ".woff2", ".ttf", ".otf", ".eot",
        }
    )

    @classmethod
    def parseLineRangeSpec(
        cls, raw_spec: str
    ) -> Tuple[Optional[Tuple[int, int, str]], Optional[str]]:
        """Parse L{start}-L{end} or L{start}-{end} into (start, end, canonical)."""
        spec = str(raw_spec or "").strip()
        m = cls.LINE_RANGE_SPEC_RE.match(spec)
        if m is None:
            if cls.MALFORMED_LINE_RANGE_RE.match(spec):
                return (
                    None,
                    f"Invalid #Lx-Ly line-range selector {spec!r}; expected Lstart-Lend with 1 <= start <= end.",
                )
            return None, None
        start_ln, end_ln = int(m.group(1)), int(m.group(2))
        if start_ln < 1 or end_ln < start_ln:
            return (
                None,
                f"Invalid #Lx-Ly line-range selector {spec!r}; expected 1 <= start <= end.",
            )
        return (start_ln, end_ln, f"L{start_ln}-L{end_ln}"), None

    @classmethod
    def splitReadSpec(cls, raw_spec: str) -> Tuple[str, Optional[str], Optional[str]]:
        """Split a [READ] entry into (rel_path, canonical_slice_spec, error)."""
        tok = str(raw_spec or "").strip().strip("`").strip("'").strip('"').strip()
        if not tok:
            return "", None, "[READ] entry must be a non-empty path string."
        if "#" not in tok:
            return tok, None, None
        path_part, sym_part = (p.strip() for p in tok.split("#", 1))
        if not path_part:
            return "", None, f"Missing file path before '#{sym_part}' in [READ] ({raw_spec!r})."
        if not sym_part:
            return "", None, f"Empty slice selector after '#' in [READ] ({raw_spec!r})."
        rng_info, rng_err = cls.parseLineRangeSpec(sym_part)
        if rng_err is not None:
            return "", None, f"{rng_err} ({raw_spec!r})"
        if rng_info is not None:
            sfx = Path(path_part).suffix.lower()
            if sfx in cls.BINARY_READ_EXTS:
                return "", None, f"Binary extension '{sfx}' cannot use #Lx-Ly in [READ] ({raw_spec!r})."
            return path_part, rng_info[2], None
        reg = PatchFormatRegistry()
        valid_slice = (
            reg.is_valid_slice_spec(sym_part, path_part)
            if reg.supports_slice(path_part)
            else reg.is_valid_slice_spec(sym_part)
        )
        if not valid_slice:
            return (
                "",
                None,
                f"Invalid #Symbol/#Section/#Lx-Ly selector {sym_part!r} in [READ] ({raw_spec!r}); "
                "expected ClassName.methodName, topLevelName, 'Heading >> Subheading', or Lstart-Lend.",
            )
        if reg.markdown_applier.supports_path(path_part):
            canon_md, _ = reg.markdown_applier.canonicalize_section_spec(sym_part)
            if canon_md is not None:
                sym_part = canon_md
        return path_part, sym_part, None

    @classmethod
    def supportsReadSlice(
        cls, target_path: Path, sym_part: str, registry: Optional[PatchFormatRegistry] = None
    ) -> bool:
        """Return True when target_path supports sym_part as #Lx-Ly or slice."""
        rng_info, rng_err = cls.parseLineRangeSpec(sym_part)
        if rng_err is not None:
            return False
        if rng_info is not None:
            return target_path.suffix.lower() not in cls.BINARY_READ_EXTS
        return (registry or PatchFormatRegistry()).supports_slice(target_path)

    @staticmethod
    def fenceForContent(text: str, min_ticks: int = 4) -> str:
        """Return a backtick fence strictly longer than any run inside text."""
        longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
        return "`" * max(min_ticks, longest + 1)

    @staticmethod
    def buildMissingFileEntry(
        norm_rel: str, target_p: Path, symbol_spec: Optional[str], req_spec: str
    ) -> Tuple[Dict[str, Any], str]:
        """Build structured metadata and reply line for a missing file."""
        miss_entry: Dict[str, Any] = {
            "rel_path": norm_rel, "requested_spec": req_spec, "name": target_p.name,
            "exists": False, "is_slice": symbol_spec is not None, "bytes": 0, "lines": 0,
            "mtime": None, "sha256_12": None, "content": None, "error": "File not found on disk.",
        }
        if symbol_spec is not None:
            miss_entry["symbol"], miss_entry["symbol_found"] = symbol_spec, False
        return miss_entry, f"\n#### {req_spec} — MISSING (not found on disk)"

    @classmethod
    def buildFullFileEntry(
        cls, norm_rel: str, target_p: Path, req_spec: str, safe_content: str,
        full_sha12: str, mtime: float, total_bytes: int, max_batch_bytes: int,
    ) -> Tuple[Optional[Dict[str, Any]], str, int, Optional[Tuple[int, Dict[str, Any]]]]:
        """Build full-file read result and fenced Markdown section."""
        encoded_len = len(safe_content.encode("utf-8"))
        if total_bytes + encoded_len > max_batch_bytes:
            return None, "", 0, (413, {"ok": False, "error": f"Combined /read-files payload exceeds {max_batch_bytes} byte batch cap."})
        line_count = PackHeadroomGuard.count_text_lines(safe_content)
        hr_tag = PackHeadroomGuard.format_path_headroom_tag(norm_rel, line_count)
        hdr_suffix = f" {hr_tag}" if hr_tag else ""
        entry: Dict[str, Any] = {
            "rel_path": norm_rel, "requested_spec": req_spec, "name": target_p.name,
            "exists": True, "is_slice": False, "bytes": encoded_len, "lines": line_count,
            "mtime": round(mtime, 3), "sha256_12": full_sha12, "content": safe_content,
        }
        if hr_tag:
            entry["oo_headroom"] = hr_tag
        fence = cls.fenceForContent(safe_content, min_ticks=4)
        section = (
            f"\n#### {norm_rel} ({line_count} lines, {encoded_len:,} bytes, sha256:{full_sha12}){hdr_suffix}\n"
            f"{fence}text\n{safe_content.rstrip()}\n{fence}"
        )
        return entry, section, encoded_len, None

    @classmethod
    def extractSymbolEntry(
        cls, norm_rel: str, target_p: Path, symbol_spec: str, req_spec: str,
        safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch_bytes: int,
    ) -> Tuple[Optional[Dict[str, Any]], str, int, bool, Optional[Tuple[int, Dict[str, Any]]]]:
        """Extract a single #Symbol slice entry and formatted Markdown section."""
        sym_info, sym_err = SymbolPatchApplier.extract_symbol_slice(safe_content, target_p.suffix, symbol_spec)
        if sym_err is not None or sym_info is None:
            err_note = sym_err or f"Symbol '{symbol_spec}' not found in {norm_rel}."
            entry: Dict[str, Any] = {
                "rel_path": norm_rel, "requested_spec": req_spec, "symbol": symbol_spec,
                "name": target_p.name, "exists": True, "is_slice": True, "symbol_found": False,
                "bytes": 0, "lines": 0, "mtime": round(mtime, 3), "sha256_12": full_sha12,
                "content": None, "error": err_note,
            }
            return entry, f"\n#### {req_spec} — SYMBOL NOT FOUND ({err_note})", 0, True, None
        slice_content = str(sym_info["content"])
        slice_bytes = len(slice_content.encode("utf-8"))
        if total_bytes + slice_bytes > max_batch_bytes:
            return None, "", 0, False, (413, {"ok": False, "error": f"Combined /read-files payload exceeds {max_batch_bytes} byte batch cap."})
        start_ln, end_ln = int(sym_info["start_line"]), int(sym_info["end_line"])
        slice_lines = max(1, end_ln - start_ln + 1)
        file_lines = PackHeadroomGuard.count_text_lines(safe_content)
        hr_tag = PackHeadroomGuard.format_path_headroom_tag(norm_rel, file_lines)
        hdr_suffix = f" {hr_tag}" if hr_tag else ""
        slice_sha12 = BridgeWorkspaceCatalog.compute_sha12_text(slice_content)
        fence = cls.fenceForContent(slice_content, min_ticks=4)
        section = (
            f"\n#### {req_spec} (lines {start_ln}-{end_ln}, {slice_lines} lines, "
            f"{slice_bytes:,} bytes, file_sha256:{full_sha12}){hdr_suffix}\n"
            f"{fence}text\n{slice_content.rstrip()}\n{fence}"
        )
        entry = {
            "rel_path": norm_rel, "requested_spec": req_spec, "symbol": str(sym_info["symbol"]),
            "kind": str(sym_info["kind"]), "start_line": start_ln, "end_line": end_ln,
            "name": target_p.name, "exists": True, "is_slice": True, "symbol_found": True,
            "bytes": slice_bytes, "lines": slice_lines, "file_lines": file_lines,
            "mtime": round(mtime, 3), "sha256_12": full_sha12,
            "slice_sha256_12": slice_sha12, "content": slice_content,
        }
        if hr_tag:
            entry["oo_headroom"] = hr_tag
        return entry, section, slice_bytes, False, None

    @classmethod
    def extractRegistrySliceEntry(
        cls, norm_rel: str, target_p: Path, symbol_spec: str, req_spec: str,
        safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch: int,
    ) -> Tuple[Optional[Dict[str, Any]], str, int, bool, Optional[Tuple[int, Dict[str, Any]]]]:
        """Extract a registered slice such as a Markdown section or #preamble."""
        slice_info, slice_err = PatchFormatRegistry().extract_slice(safe_content, target_p, symbol_spec)
        if slice_err is not None or slice_info is None:
            reason = slice_err or f"Section {symbol_spec!r} not found in {norm_rel}."
            miss_entry = {
                "rel_path": norm_rel, "requested_spec": req_spec, "exists": True, "is_slice": True,
                "symbol": symbol_spec, "symbol_found": False, "bytes": 0, "lines": 0,
                "sha256_12": full_sha12, "file_sha256_12": full_sha12, "mtime": round(mtime, 3), "error": reason,
            }
            return miss_entry, f"#### {req_spec} (SYMBOL NOT FOUND — file_sha256:{full_sha12})\n- {reason}", 0, True, None
        slice_text = str(slice_info.get("slice") or "")
        slice_bytes = len(slice_text.encode("utf-8"))
        if total_bytes + slice_bytes > max_batch:
            return None, "", 0, False, (
                413,
                {"ok": False, "error": f"Combined /read-files payload exceeds {max_batch} byte cap at {req_spec} ({total_bytes + slice_bytes} bytes)."},
            )
        start_line = int(slice_info.get("start_line") or 1)
        end_line = int(slice_info.get("end_line") or start_line)
        line_count = len(slice_text.splitlines()) if slice_text else 0
        fence = cls.fenceForContent(slice_text)
        sec_txt = (
            f"#### {req_spec} (lines {start_line}-{end_line}, {line_count} lines, "
            f"{slice_bytes:,} bytes, file_sha256:{full_sha12})\n"
            f"{fence}text\n{slice_text.rstrip(chr(10))}\n{fence}"
        )
        entry = {
            "rel_path": norm_rel, "requested_spec": req_spec, "exists": True, "is_slice": True,
            "symbol": str(slice_info.get("symbol") or symbol_spec),
            "symbol_kind": str(slice_info.get("kind") or "section"), "symbol_found": True,
            "start_line": start_line, "end_line": end_line, "lines": line_count, "bytes": slice_bytes,
            "sha256_12": BridgeWorkspaceCatalog.compute_sha12_text(slice_text),
            "file_sha256_12": full_sha12, "mtime": round(mtime, 3), "content": slice_text,
        }
        return entry, sec_txt, slice_bytes, False, None

    @classmethod
    def extractLineRangeEntry(
        cls, norm_rel: str, target_p: Path, start_ln: int, end_ln: int, canon_range: str,
        req_spec: str, safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch: int,
    ) -> Tuple[Optional[Dict[str, Any]], str, int, bool, Optional[Tuple[int, Dict[str, Any]]]]:
        """Extract a 1-based inclusive #Lx-Ly line-range slice."""
        all_lines = safe_content.splitlines()
        total_lines = len(all_lines)
        if total_lines == 0 or start_ln > total_lines:
            reason = f"Line range {canon_range} starts past EOF ({total_lines} lines) in {norm_rel}."
            miss_entry: Dict[str, Any] = {
                "rel_path": norm_rel, "requested_spec": req_spec, "name": target_p.name,
                "exists": True, "is_slice": True, "symbol": canon_range, "line_range": canon_range,
                "kind": "line_range", "symbol_found": False, "bytes": 0, "lines": 0,
                "mtime": round(mtime, 3), "sha256_12": full_sha12, "file_sha256_12": full_sha12,
                "content": None, "error": reason,
            }
            return miss_entry, f"\n#### {req_spec} — LINE RANGE OUT OF BOUNDS ({reason})", 0, True, None
        eff_end = min(end_ln, total_lines)
        picked = all_lines[start_ln - 1 : eff_end]
        has_nl = safe_content.endswith("\n") or eff_end < total_lines
        slice_content = "\n".join(picked) + ("\n" if picked and has_nl else "")
        slice_bytes = len(slice_content.encode("utf-8"))
        if total_bytes + slice_bytes > max_batch:
            return None, "", 0, False, (413, {"ok": False, "error": f"Combined /read-files payload exceeds {max_batch} byte batch cap."})
        slice_lines = len(picked)
        hr_tag = PackHeadroomGuard.format_path_headroom_tag(norm_rel, total_lines)
        hdr_suffix = f" {hr_tag}" if hr_tag else ""
        slice_sha12 = BridgeWorkspaceCatalog.compute_sha12_text(slice_content)
        fence = cls.fenceForContent(slice_content, min_ticks=4)
        section = (
            f"\n#### {req_spec} (lines {start_ln}-{eff_end}, {slice_lines} lines, "
            f"{slice_bytes:,} bytes, file_sha256:{full_sha12}){hdr_suffix}\n"
            f"{fence}text\n{slice_content.rstrip()}\n{fence}"
        )
        entry: Dict[str, Any] = {
            "rel_path": norm_rel, "requested_spec": req_spec, "name": target_p.name,
            "exists": True, "is_slice": True, "symbol": canon_range, "line_range": canon_range,
            "kind": "line_range", "symbol_found": True, "start_line": start_ln, "end_line": eff_end,
            "bytes": slice_bytes, "lines": slice_lines, "file_lines": total_lines,
            "mtime": round(mtime, 3), "sha256_12": full_sha12, "file_sha256_12": full_sha12,
            "slice_sha256_12": slice_sha12, "content": slice_content,
        }
        if hr_tag:
            entry["oo_headroom"] = hr_tag
        return entry, section, slice_bytes, False, None

    @classmethod
    def readSingleParsedSpec(
        cls, norm_rel: str, target_p: Path, symbol_spec: Optional[str], req_spec: str,
        total_bytes: int, max_single: int, max_batch: int,
        is_text_file_fn: Optional[Callable[[Path], bool]],
        paths: Optional[WorkspacePaths] = None,
    ) -> Tuple[Optional[Dict[str, Any]], str, int, bool, bool, Optional[Tuple[int, Dict[str, Any]]]]:
        """Read one validated file or #Symbol/#Section/#Lx-Ly spec."""
        if not target_p.is_file():
            m_entry, m_sec = cls.buildMissingFileEntry(norm_rel, target_p, symbol_spec, req_spec)
            return m_entry, m_sec, 0, True, False, None
        if target_p.suffix.lower() in cls.BINARY_READ_EXTS or (is_text_file_fn is not None and not is_text_file_fn(target_p)):
            return None, "", 0, False, False, (400, {"ok": False, "error": f"Binary file cannot be read via /read-files: {norm_rel}"})
        try:
            st = target_p.stat()
        except OSError as exc:
            return None, "", 0, False, False, (400, {"ok": False, "error": f"Cannot stat {norm_rel}: {exc}"})
        if st.st_size > max_single:
            return None, "", 0, False, False, (
                413, {"ok": False, "error": f"File exceeds {max_single} byte /read-files cap: {norm_rel} ({st.st_size} bytes)."},
            )
        raw_bytes = target_p.read_bytes()
        if b"\x00" in raw_bytes[:8192]:
            return None, "", 0, False, False, (400, {"ok": False, "error": f"Binary file cannot be read via /read-files: {norm_rel}"})
        raw_content = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        safe_content = ProjectBundler.redact_bundle_secrets(raw_content, norm_rel)
        full_sha12 = BridgeWorkspaceCatalog.compute_sha12_text(safe_content)
        if symbol_spec is None:
            entry, sec, add_b, err = cls.buildFullFileEntry(
                norm_rel, target_p, req_spec, safe_content, full_sha12, st.st_mtime, total_bytes, max_batch
            )
            miss_sym = False
        elif (rng_info := cls.parseLineRangeSpec(symbol_spec)[0]) is not None:
            entry, sec, add_b, miss_sym, err = cls.extractLineRangeEntry(
                norm_rel, target_p, rng_info[0], rng_info[1], rng_info[2],
                req_spec, safe_content, full_sha12, st.st_mtime, total_bytes, max_batch,
            )
        elif SymbolPatchApplier.supports_path(target_p):
            entry, sec, add_b, miss_sym, err = cls.extractSymbolEntry(
                norm_rel, target_p, symbol_spec, req_spec, safe_content, full_sha12, st.st_mtime, total_bytes, max_batch
            )
        else:
            entry, sec, add_b, miss_sym, err = cls.extractRegistrySliceEntry(
                norm_rel, target_p, symbol_spec, req_spec, safe_content, full_sha12, st.st_mtime, total_bytes, max_batch
            )
        if err is None and entry is not None and not miss_sym:
            sec = OoHeadroomTrailerFormatter.augmentReadEntry(norm_rel, target_p, safe_content, entry, sec, paths=paths)
            if (db := PackHeadroomGuard.format_danger_zone_banner(norm_rel, safe_content)):
                entry["oo_danger_banner"], sec = db, PackHeadroomGuard.append_danger_zone_section(sec, norm_rel, safe_content)
        return entry, sec, add_b, False, miss_sym, err
