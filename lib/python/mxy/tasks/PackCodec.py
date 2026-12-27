"""Self-documenting, lossless, digest-verified codec for METACLAW packs."""

from __future__ import annotations

import datetime
import hashlib
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from mxy.core import workspace  # PromptLoader
from .ProjectBundler import ProjectBundler


class PackCodec:
    """Packs and digest-verifies METACLAW multi-file bundles safely."""

    PACK_HEADER = "# METACLAW MULTI-FILE PACK"
    DEFAULT_SEP_LEN = 88
    WMC_UNPACK_CMD = (
        "python3 tasks/bin/scan_workspace.py --unpack <pack_file> -o <dest_dir>"
    )
    STANDALONE_UNPACK_SCRIPT = (
        "import hashlib,pathlib,re,sys;"
        "p,d=pathlib.Path(sys.argv[1]),pathlib.Path(sys.argv[2]).resolve();"
        't=re.sub(r"\\n\\[WMC-FILE-PAD [^\\n]*\\]\\n?\\Z","",'
        'p.read_text("utf-8").replace("\\r\\n","\\n"));'
        'm=dict(re.findall(r"^  - (.+?)\\s+\\|\\s+\\d+\\s+lines\\s+\\|\\s+'
        '[\\d,]+\\s+B\\s+\\|\\s+sha256:([0-9a-f]{12})$",t,re.M));'
        's=re.search(r"^(={88,})\\nFILE: ",t,re.M).group(1);'
        'ms=list(re.finditer(rf"^{s}\\nFILE: ([^\\n(]+?)(?: \\([^\\n]*\\))?'
        '(?: \\[[^\\n]*\\])?\\n{s}\\n",t,re.M));'
        'assert len(ms)==len(m),"count mismatch";'
        '[(o.parent.mkdir(parents=True,exist_ok=True),'
        'o.write_text(b,"utf-8")) '
        'if (not r.startswith("/") and "\\\\" not in r '
        'and ".." not in r.split("/") and ":" not in r.split("/")[0] '
        "and o.resolve().is_relative_to(d) "
        'and hashlib.sha256(b.encode("utf-8")).hexdigest()[:12]==m.get(r)) '
        "else (_ for _ in ()).throw(ValueError(r)) "
        "for i,x in enumerate(ms) "
        "for r in [x.group(1).strip()] "
        "for b in [t[x.end():ms[i+1].start()-1] if i+1<len(ms) else t[x.end():]] "
        "for o in [d/r]]"
    )
    STANDALONE_UNPACK_CMD = (
        f"python3 -c '{STANDALONE_UNPACK_SCRIPT}' <pack_file> <dest_dir>"
    )

    _FIRST_DIVIDER_RE = re.compile(
        r"^(?P<sep>={88,})\nFILE:[ ]+(?P<rel>[^\n(]+?)"
        r"(?:[ ]+\([^\n]*\))?(?:[ ]+\[[^\n]*\])?\n(?P=sep)\n",
        re.MULTILINE,
    )
    _MANIFEST_ROW_RE = re.compile(
        r"^  - (?P<rel>.+?)\s+\|\s+(?P<lines>\d+)\s+lines\s+\|\s+"
        r"(?P<bytes>[\d,]+)\s+B\s+\|\s+sha256:(?P<sha>[0-9a-f]{12})$"
    )
    _BANNER_META_RE = re.compile(
        r"^(?P<lines>\d+)\s+lines,\s+(?P<bytes>[\d,]+)\s+bytes$"
    )
    _EOF_PAD_RE = re.compile(r"\n\[WMC-FILE-PAD [^\n]*\]\n?\Z")
    _DRIVE_RE = re.compile(r"^[A-Za-z]:")

    @classmethod
    def _stripEofPad(cls, norm_text: str) -> str:
        """Remove an optional trailing WMC-FILE-PAD trailer from normalized text."""
        return cls._EOF_PAD_RE.sub("", norm_text)

    @classmethod
    def _sectionRegex(cls, sep: str) -> re.Pattern[str]:
        """Build a section-banner regex anchored to exact divider sep."""
        esc = re.escape(sep)
        return re.compile(
            rf"^{esc}\nFILE:[ ]+(?P<rel>[^\n(]+?)"
            rf"(?:[ ]+\((?P<meta>[^\n)]*)\))?(?:[ ]+\[[^\n]*\])?\n{esc}\n",
            re.MULTILINE,
        )

    @classmethod
    def validateSafeRelPath(cls, raw_rel: str) -> str:
        """Validate a pack-relative POSIX path, rejecting traversal and drives."""
        if not isinstance(raw_rel, str):
            raise ValueError(f"Unsafe pack path {raw_rel!r}: expected string.")
        if "\x00" in raw_rel or "\r" in raw_rel or "\n" in raw_rel:
            raise ValueError(f"Unsafe pack path {raw_rel!r}: control or NUL byte.")
        clean = raw_rel.strip()
        if not clean:
            raise ValueError("Unsafe pack path: empty relative path.")
        if "\\" in clean:
            raise ValueError(f"Unsafe pack path {raw_rel!r}: backslash not allowed.")
        if clean.startswith("/") or clean.startswith("~"):
            raise ValueError(f"Unsafe pack path {raw_rel!r}: absolute path blocked.")
        if cls._DRIVE_RE.match(clean):
            raise ValueError(f"Unsafe pack path {raw_rel!r}: drive prefix blocked.")
        if clean.endswith("/") or "//" in clean:
            raise ValueError(f"Unsafe pack path {raw_rel!r}: empty path segment.")
        parts = clean.split("/")
        if ":" in parts[0]:
            raise ValueError(f"Unsafe pack path {raw_rel!r}: drive prefix blocked.")
        for seg in parts:
            if seg in ("", ".", ".."):
                raise ValueError(f"Unsafe pack path {raw_rel!r}: traversal segment.")
        return clean

    @classmethod
    def resolveSafeDestPath(cls, dest_dir: Path, raw_rel: str) -> Tuple[str, Path]:
        """Resolve raw_rel strictly inside dest_dir, rejecting symlinks and escapes."""
        clean_rel = cls.validateSafeRelPath(raw_rel)
        root_real = Path(dest_dir).expanduser().resolve()
        cur = root_real
        for part in clean_rel.split("/"):
            cur = cur / part
            if cur.is_symlink():
                raise ValueError(
                    f"Unsafe unpack target {clean_rel!r}: symlink component blocked."
                )
        resolved = cur.resolve()
        if resolved == root_real or not resolved.is_relative_to(root_real):
            raise ValueError(
                f"Unsafe unpack target {clean_rel!r}: escapes destination directory."
            )
        return clean_rel, resolved

    @classmethod
    def buildPackHeader(
        cls,
        resolved_base: Path,
        collected: Sequence[Tuple[str, str, int, int, str]],
        total_lines: int,
        total_bytes: int,
    ) -> List[str]:
        """Render self-documenting METACLAW multi-file pack header and manifest."""
        raw_guide = workspace.PromptLoader(
            projects_root=resolved_base
        ).readPromptTemplate("pack_header_guide")
        if not raw_guide:
            raw_guide = workspace.PromptLoader().readPromptTemplate("pack_header_guide")
        guide_lines = [
            f"# {ln.strip()}" if idx == 0 else f"#   {ln}"
            for idx, ln in enumerate(
                line for line in raw_guide.splitlines() if line.strip()
            )
        ]
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        manifest_rows = [
            f"  - {lbl:<56} | {f_lines:>5} lines | {f_bytes:>8,} B | sha256:{f_sha}"
            for lbl, _txt, f_lines, f_bytes, f_sha in collected
        ]
        return [
            cls.PACK_HEADER,
            f"# Generated : {stamp}",
            f"# Files     : {len(collected)} ({total_lines:,} lines, {total_bytes:,} bytes)",
            *guide_lines,
            "# Mechanical Extraction (Digest-Verified Unpack):",
            f"#   WMC CLI    : {cls.WMC_UNPACK_CMD}",
            "#   Standalone : Copy-paste Python 3 stdlib command for external hosts:",
            f"#   {cls.STANDALONE_UNPACK_CMD}",
            "# Manifest  :",
            *manifest_rows,
            "",
        ]

    @classmethod
    def parseManifest(cls, raw_text: str) -> List[Dict[str, Any]]:
        """Parse manifest rows preceding the first FILE divider into metadata dicts."""
        norm = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        first_hit = cls._FIRST_DIVIDER_RE.search(norm)
        hdr = norm[: first_hit.start()] if first_hit is not None else norm
        rows: List[Dict[str, Any]] = []
        in_manifest = False
        for line in hdr.splitlines():
            if line.strip().startswith("# Manifest"):
                in_manifest = True
                continue
            if not in_manifest:
                continue
            if not line.strip():
                if rows:
                    break
                continue
            match = cls._MANIFEST_ROW_RE.match(line)
            if not match:
                continue
            rows.append(
                {
                    "rel_path": match.group("rel").strip(),
                    "lines": int(match.group("lines")),
                    "bytes": int(match.group("bytes").replace(",", "")),
                    "sha256_12": match.group("sha").lower(),
                }
            )
        return rows

    @classmethod
    def unwrapBundle(cls, raw_text: str) -> Optional[List[Tuple[str, str]]]:
        """Unwrap a METACLAW bundle or multi-file pack into (rel_path, body) pairs."""
        norm = cls._stripEofPad(raw_text.replace("\r\n", "\n").replace("\r", "\n"))
        head = norm.lstrip()
        if not head.startswith("# METACLAW "):
            return None
        first_hit = cls._FIRST_DIVIDER_RE.search(norm)
        if first_hit is None:
            return None
        is_pack = head.startswith(cls.PACK_HEADER)
        matches = list(cls._sectionRegex(first_hit.group("sep")).finditer(norm))
        if not matches:
            return None

        extracted: List[Tuple[str, str]] = []
        for idx, m in enumerate(matches):
            rel = m.group("rel").strip()
            body_start = m.end()
            body_end = matches[idx + 1].start() if (idx + 1 < len(matches)) else len(norm)
            raw_slice = norm[body_start:body_end]
            if is_pack:
                if idx + 1 < len(matches) and raw_slice.endswith("\n"):
                    body = raw_slice[:-1]
                else:
                    body = raw_slice
            else:
                body = raw_slice.rstrip("\n") + "\n" if raw_slice else ""
            nested = cls.unwrapBundle(body)
            if nested is not None:
                extracted.extend(nested)
            else:
                extracted.append((rel, body))
        return extracted

    @classmethod
    def packFiles(
        cls,
        base_dir: Path,
        rel_paths: Iterable[str],
        output_path: Path,
        ignore_missing: bool = False,
    ) -> Tuple[int, int, Path]:
        """Flatten nested METACLAW bundles and pack files verbatim with SHA-256."""
        resolved_base = Path(base_dir).expanduser().resolve()
        ordered_labels: List[str] = []
        content_by_label: Dict[str, str] = {}

        def upsert_entry(label: str, raw_body: str) -> None:
            norm = raw_body.replace("\r\n", "\n").replace("\r", "\n")
            safe = ProjectBundler.redact_bundle_secrets(norm, label)
            if safe and not safe.endswith("\n"):
                safe += "\n"
            if label not in content_by_label:
                ordered_labels.append(label)
            content_by_label[label] = safe

        for raw in rel_paths:
            token = str(raw or "").strip()
            if not token:
                continue
            cand = Path(token).expanduser()
            fpath = cand.resolve() if cand.is_absolute() else (resolved_base / cand).resolve()
            if not fpath.is_file():
                if ignore_missing:
                    print(f"[SKIP] Missing or non-file path skipped: {token}", file=sys.stderr)
                    continue
                raise FileNotFoundError(f"Cannot pack missing file: {token}")
            raw_content = fpath.read_text(encoding="utf-8", errors="replace")
            unwrapped = cls.unwrapBundle(raw_content)
            if unwrapped is not None:
                for sub_rel, sub_body in unwrapped:
                    upsert_entry(sub_rel, sub_body)
                continue
            try:
                label = fpath.relative_to(resolved_base).as_posix()
            except ValueError:
                label = fpath.as_posix()
            upsert_entry(label, raw_content)

        if not ordered_labels:
            raise FileNotFoundError("No valid files found to pack.")

        collected: List[Tuple[str, str, int, int, str]] = []
        total_bytes = total_lines = 0
        for lbl in ordered_labels:
            txt = content_by_label[lbl]
            raw_b = txt.encode("utf-8")
            f_bytes, f_lines = len(raw_b), txt.count("\n")
            f_sha = hashlib.sha256(raw_b).hexdigest()[:12]
            collected.append((lbl, txt, f_lines, f_bytes, f_sha))
            total_bytes += f_bytes
            total_lines += f_lines

        sep_len = cls.DEFAULT_SEP_LEN
        while any((("=" * sep_len) + "\nFILE: ") in item[1] for item in collected):
            sep_len += 4
        sep = "=" * sep_len
        header = cls.buildPackHeader(resolved_base, collected, total_lines, total_bytes)
        body_sections = [
            f"{sep}\nFILE: {lbl} ({f_lines} lines, {f_bytes:,} bytes)\n{sep}\n{txt}"
            for lbl, txt, f_lines, f_bytes, _f_sha in collected
        ]
        resolved_out = Path(output_path).expanduser().resolve()
        cls._writeTextAtomic(resolved_out, "\n".join(header) + "\n" + "\n".join(body_sections))
        return len(collected), total_bytes, resolved_out

    @classmethod
    def _parseSections(cls, norm_text: str) -> List[Dict[str, Any]]:
        """Extract ordered FILE sections with verbatim body and banner metadata."""
        first_hit = cls._FIRST_DIVIDER_RE.search(norm_text)
        if first_hit is None:
            raise ValueError("Invalid pack: missing FILE section divider banners.")
        matches = list(cls._sectionRegex(first_hit.group("sep")).finditer(norm_text))
        if not matches:
            raise ValueError("Invalid pack: no FILE sections found.")
        sections: List[Dict[str, Any]] = []
        for idx, m in enumerate(matches):
            body_start = m.end()
            body_end = matches[idx + 1].start() if (idx + 1 < len(matches)) else len(norm_text)
            raw_slice = norm_text[body_start:body_end]
            body = raw_slice[:-1] if (idx + 1 < len(matches) and raw_slice.endswith("\n")) else raw_slice
            meta_str = (m.group("meta") or "").strip()
            b_lines: Optional[int] = None
            b_bytes: Optional[int] = None
            meta_m = cls._BANNER_META_RE.match(meta_str)
            if meta_m:
                b_lines = int(meta_m.group("lines"))
                b_bytes = int(meta_m.group("bytes").replace(",", ""))
            sections.append(
                {
                    "rel_path": m.group("rel").strip(),
                    "body": body,
                    "banner_lines": b_lines,
                    "banner_bytes": b_bytes,
                }
            )
        return sections

    @classmethod
    def _verifySingleEntry(
        cls,
        manifest_row: Dict[str, Any],
        section: Dict[str, Any],
        dest_dir: Optional[Path],
    ) -> Dict[str, Any]:
        """Validate path safety, banner parity, lines, bytes, and sha256:12."""
        rel = manifest_row["rel_path"]
        sec_rel = section["rel_path"]
        if rel != sec_rel:
            raise ValueError(
                f"Pack manifest/section mismatch: expected {rel!r}, found {sec_rel!r}."
            )
        if dest_dir is not None:
            clean_rel, target_p = cls.resolveSafeDestPath(dest_dir, rel)
        else:
            clean_rel, target_p = cls.validateSafeRelPath(rel), None

        body = section["body"]
        raw_b = body.encode("utf-8")
        actual_lines = body.count("\n")
        actual_bytes = len(raw_b)
        actual_sha = hashlib.sha256(raw_b).hexdigest()[:12]
        exp_lines = manifest_row["lines"]
        exp_bytes = manifest_row["bytes"]
        exp_sha = manifest_row["sha256_12"]

        if (
            actual_lines != exp_lines
            or actual_bytes != exp_bytes
            or actual_sha != exp_sha
        ):
            raise ValueError(
                f"Digest/size mismatch for {clean_rel}: "
                f"expected ({exp_lines} lines, {exp_bytes} B, sha256:{exp_sha}), "
                f"got ({actual_lines} lines, {actual_bytes} B, sha256:{actual_sha})."
            )
        if section["banner_lines"] is not None and section["banner_lines"] != exp_lines:
            raise ValueError(
                f"Banner line count mismatch for {clean_rel}: "
                f"manifest={exp_lines}, banner={section['banner_lines']}."
            )
        if section["banner_bytes"] is not None and section["banner_bytes"] != exp_bytes:
            raise ValueError(
                f"Banner byte count mismatch for {clean_rel}: "
                f"manifest={exp_bytes}, banner={section['banner_bytes']}."
            )
        return {
            "rel_path": clean_rel,
            "target_path": target_p,
            "lines": actual_lines,
            "bytes": actual_bytes,
            "sha256_12": actual_sha,
            "body": body,
        }

    @classmethod
    def verifyPack(
        cls,
        pack_path: Path,
        dest_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Parse and verify every manifest entry, path, size, line count, and digest."""
        resolved_pack = Path(pack_path).expanduser().resolve()
        if not resolved_pack.is_file():
            raise FileNotFoundError(f"Pack file not found: {pack_path}")
        raw_text = resolved_pack.read_text(encoding="utf-8")
        norm = cls._stripEofPad(raw_text.replace("\r\n", "\n").replace("\r", "\n"))
        if not norm.lstrip().startswith(cls.PACK_HEADER):
            raise ValueError(
                f"Not a valid METACLAW multi-file pack: {resolved_pack.name}"
            )
        manifest = cls.parseManifest(norm)
        if not manifest:
            raise ValueError("Invalid pack: missing or empty # Manifest section.")
        seen_rels: set[str] = set()
        for row in manifest:
            if row["rel_path"] in seen_rels:
                raise ValueError(f"Duplicate manifest entry: {row['rel_path']!r}")
            seen_rels.add(row["rel_path"])

        sections = cls._parseSections(norm)
        if len(sections) != len(manifest):
            raise ValueError(
                f"Pack truncation or section mismatch: manifest lists "
                f"{len(manifest)} file(s), found {len(sections)} section(s)."
            )

        entries = [
            cls._verifySingleEntry(row, sec, dest_dir)
            for row, sec in zip(manifest, sections)
        ]
        return {
            "ok": True,
            "pack_path": str(resolved_pack),
            "file_count": len(entries),
            "total_lines": sum(e["lines"] for e in entries),
            "total_bytes": sum(e["bytes"] for e in entries),
            "entries": entries,
        }

    @staticmethod
    def _writeTextAtomic(target_path: Path, text: str) -> None:
        """Atomically write LF-preserving UTF-8 bytes to target_path."""
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_name(f".{target_path.name}.tmp")
        tmp_path.write_bytes(text.encode("utf-8"))
        tmp_path.replace(target_path)

    @classmethod
    def unpackPack(
        cls,
        pack_path: Path,
        dest_dir: Optional[Path] = None,
        dry_run: bool = False,
        verify_only: bool = False,
    ) -> Dict[str, Any]:
        """Verify all files before writing, then extract verbatim into dest_dir."""
        if not verify_only and dest_dir is None:
            raise ValueError(
                "Output directory (-o/--output) is required unless --verify-only is set."
            )
        resolved_dest = Path(dest_dir).expanduser().resolve() if dest_dir is not None else None
        verified = cls.verifyPack(pack_path, dest_dir=resolved_dest)
        verified_rels = [e["rel_path"] for e in verified["entries"]]
        written_rels: List[str] = []

        if verify_only:
            mode = "verify_only"
        elif dry_run:
            mode = "dry_run"
        else:
            mode = "unpack"
            assert resolved_dest is not None
            resolved_dest.mkdir(parents=True, exist_ok=True)
            for entry in verified["entries"]:
                _rel, safe_target = cls.resolveSafeDestPath(resolved_dest, entry["rel_path"])
                cls._writeTextAtomic(safe_target, entry["body"])
                written_rels.append(entry["rel_path"])

        return {
            "ok": True,
            "mode": mode,
            "pack_path": verified["pack_path"],
            "dest_dir": str(resolved_dest) if resolved_dest is not None else None,
            "file_count": verified["file_count"],
            "total_lines": verified["total_lines"],
            "total_bytes": verified["total_bytes"],
            "verified_files": verified_rels,
            "written_files": written_rels,
        }
