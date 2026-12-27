"""CLI --sprint launch file parser, short pack namer, & Gemini download locator."""

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.WorkspacePaths import WorkspacePaths


class CaptureLaunchAndDownloadHelper:
    """Handles CLI sprint launch payloads, <=20-char pack slugs, and download discovery."""

    VALID_EXTS = (".md", ".markdown", ".txt", ".text")
    MAX_PACK_NAME_CHARS = 14
    CODE_ARTIFACT_EXTS = (
        ".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx",
        ".sh", ".bash", ".zsh", ".el", ".html", ".htm", ".css", ".scss",
        ".wasm", ".c", ".h", ".cpp", ".rs", ".go",
    )
    DISALLOWED_SPRINT_LAUNCH_CHANNELS = (
        "FILE",
        "FILE_PART",
        "PATCH",
        "JSON",
        "TODO",
        "REM",
        "ADD",
        "PROBE",
        "READ",
        "ATTACH",
        "SPRINT_UPDATE",
    )
    _SPRINT_TAG_RE = re.compile(r"(\[SPRINT\]\s*)([\s\S]*?)(\s*\[/SPRINT\])", re.IGNORECASE)
    _SLUG_CLEAN_RE = re.compile(r"[^A-Za-z0-9_.-]+")

    @staticmethod
    def _fnv1a_hex4(text: str) -> str:
        """Compute deterministic 4-hex 32-bit FNV-1a digest matching JavaScript."""
        h = 0x811C9DC5
        for ch in str(text or ""):
            h ^= ord(ch)
            h = (h * 0x01000193) & 0xFFFFFFFF
        return f"{h:08x}"[:4]

    @classmethod
    def _clean_slug_token(cls, raw: Any, fallback: str = "sp") -> str:
        """Sanitize an identifier token to safe [A-Za-z0-9_.-] characters."""
        cleaned = cls._SLUG_CLEAN_RE.sub("_", str(raw or "").strip())
        cleaned = re.sub(r"\.{2,}", ".", re.sub(r"_+", "_", cleaned)).strip("._-")
        return cleaned or fallback

    @classmethod
    def format_short_pack_name(
        cls,
        raw_name: Any = None,
        sprint_id: str = "",
        batch_id: str = "",
        default_name: str = "pack.txt",
        max_chars: int = MAX_PACK_NAME_CHARS,
    ) -> str:
        """Format a deterministic <= 14-char .txt pack filename from sprint_id/batch_id or raw_name."""
        cap = max(10, int(max_chars or cls.MAX_PACK_NAME_CHARS))
        stem_cap = cap - 4

        if sprint_id and str(sprint_id).strip() and not (raw_name and str(raw_name).strip()):
            s_slug = cls._clean_slug_token(sprint_id, "sp")
            b_raw = str(batch_id or "").strip()
            if not b_raw:
                for cand in (f"sprint_{s_slug}", f"sp_{s_slug}", s_slug):
                    if len(cand) <= stem_cap:
                        return f"{cand}.txt"
                sig = cls._fnv1a_hex4(s_slug)
                head = s_slug[: max(1, stem_cap - 8)].rstrip("._-") or "s"
                return f"sp_{head}_{sig}.txt"
            b_slug = cls._clean_slug_token(b_raw, "b")
            for cand in (f"sprint_{s_slug}_{b_slug}", f"sp_{s_slug}_{b_slug}", f"{s_slug}_{b_slug}"):
                if len(cand) <= stem_cap:
                    return f"{cand}.txt"
            sig = cls._fnv1a_hex4(f"{s_slug}:{b_slug}:")
            rem = max(2, stem_cap - 5)
            s_bud = max(1, (rem - 1) // 2)
            b_bud = max(1, rem - 1 - s_bud)
            s_head = s_slug[:s_bud].rstrip("._-") or "s"
            b_head = b_slug[:b_bud].rstrip("._-") or "b"
            return f"{s_head}_{b_head}_{sig}.txt"

        explicit = str(raw_name or "").strip() or default_name
        base = explicit[:-4] if explicit.lower().endswith(".txt") else explicit
        clean_base = cls._clean_slug_token(base, "pack")
        if len(clean_base) <= stem_cap:
            return f"{clean_base}.txt"
        sig = cls._fnv1a_hex4(explicit)
        head = clean_base[: max(1, stem_cap - 5)].rstrip("._-") or "p"
        return f"{head}_{sig}.txt"

    @classmethod
    def is_data_only_artifact_path(cls, raw_path: Any) -> bool:
        """Return True when raw_path is a safe non-code artifact under proj/data/...."""
        if not isinstance(raw_path, str):
            return False
        clean = raw_path.strip()
        while clean.startswith("./"):
            clean = clean[2:].strip()
        if not clean or "\\" in clean or clean.startswith(("/", "~")):
            return False
        parts = clean.split("/")
        if len(parts) < 3 or parts[0] == "config" or parts[1] != "data":
            return False
        if any(not seg or seg in (".", "..") for seg in parts):
            return False
        leaf = parts[-1].lower()
        dot_idx = leaf.rfind(".")
        if dot_idx <= 0 or dot_idx == len(leaf) - 1:
            return False
        return not leaf.endswith(cls.CODE_ARTIFACT_EXTS)

    @classmethod
    def is_data_only_launch_payload(cls, payload: Any) -> bool:
        """Return True when payload sets data_only: true or 100% of batch expected_files are data artifacts."""
        if not isinstance(payload, dict):
            return False
        if payload.get("data_only") is True or payload.get("dataOnly") is True:
            return True
        batches = payload.get("batches")
        if not isinstance(batches, list) or not batches:
            return False
        real = [b for b in batches if isinstance(b, dict) and not b.get("synthetic") and str(b.get("id")) != "0"]
        if not real:
            return False
        all_files: List[str] = []
        for batch in real:
            exp = batch.get("expected_files")
            if not isinstance(exp, list) or not exp:
                return False
            all_files.extend(str(f) for f in exp)
        return bool(all_files) and all(cls.is_data_only_artifact_path(p) for p in all_files)

    @staticmethod
    def is_batchless_sprint_object(raw_obj: Any) -> bool:
        """Return True if raw_obj is a dict whose 'batches' field is absent, None, or []."""
        if not isinstance(raw_obj, dict):
            return False
        if "batches" not in raw_obj or raw_obj["batches"] is None:
            return True
        return isinstance(raw_obj["batches"], list) and len(raw_obj["batches"]) == 0

    @classmethod
    def _prepare_and_enrich_sprint_dict(
        cls, raw_obj: Dict[str, Any]
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate name/title and data_only fields and backfill legacy title when only name is given."""
        if raw_obj.get("name") is not None and not isinstance(raw_obj.get("name"), str):
            return None, "[SPRINT] 'name' must be a non-empty string."
        if raw_obj.get("title") is not None and not isinstance(raw_obj.get("title"), str):
            return None, "[SPRINT] 'title' must be a non-empty string."
        if raw_obj.get("data_only") is not None and not isinstance(raw_obj.get("data_only"), bool):
            return None, "[SPRINT] 'data_only' must be a boolean."
        norm = dict(raw_obj)
        raw_name = norm.get("name").strip() if isinstance(norm.get("name"), str) else ""
        raw_title = norm.get("title").strip() if isinstance(norm.get("title"), str) else ""
        if raw_name and not raw_title:
            norm["title"] = raw_name
        if isinstance(norm.get("batches"), list):
            next_batches = []
            for b_item in norm["batches"]:
                if isinstance(b_item, dict):
                    b_copy = dict(b_item)
                    b_name = b_copy.get("name").strip() if isinstance(b_copy.get("name"), str) else ""
                    b_title = b_copy.get("title").strip() if isinstance(b_copy.get("title"), str) else ""
                    if b_name and not b_title:
                        b_copy["title"] = b_name
                    next_batches.append(b_copy)
                else:
                    next_batches.append(b_item)
            norm["batches"] = next_batches
        return norm, None

    @classmethod
    def _finalize_launch_payload(
        cls, payload: Dict[str, Any], raw_src: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Populate canonical name, title, and data_only keys on a validated launch payload."""
        out = dict(payload)
        src_name = raw_src.get("name").strip() if isinstance(raw_src, dict) and isinstance(raw_src.get("name"), str) else ""
        display = src_name or str(out.get("name") or out.get("title") or "").strip()
        out["name"] = display
        out["title"] = str(out.get("title") or display)
        explicit_do = bool(raw_src.get("data_only")) if isinstance(raw_src, dict) and isinstance(raw_src.get("data_only"), bool) else False
        out["data_only"] = bool(out.get("data_only") or explicit_do)
        return out

    @classmethod
    def parse_sprint_launch_text(
        cls,
        parser: Any,
        raw_text: str,
        seed_validator: Callable[
            [WorkspacePaths, CodeValidator, str], Tuple[Optional[Dict[str, Any]], Optional[str]]
        ],
        manifest_validator: Callable[
            [WorkspacePaths, CodeValidator, str], Tuple[Optional[Dict[str, Any]], Optional[str]]
        ],
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
        """Parse a --sprint file payload (tagged [SPRINT] or raw JSON) into ('seed'|'manifest', payload, err)."""
        trimmed = str(raw_text or "").strip()
        if not trimmed:
            return None, None, "Sprint file is empty."

        if "[SPRINT]" in trimmed.upper():
            raw_inner_obj: Optional[Dict[str, Any]] = None
            m_tag = cls._SPRINT_TAG_RE.search(trimmed)
            eff_text = trimmed
            if m_tag:
                cand_obj, c_err = parser.validator.validate_json_block(m_tag.group(2))
                if c_err is None and isinstance(cand_obj, dict):
                    prep_obj, p_err = cls._prepare_and_enrich_sprint_dict(cand_obj)
                    if p_err is not None or prep_obj is None:
                        return None, None, p_err
                    raw_inner_obj = cand_obj
                    eff_text = (
                        trimmed[: m_tag.start()]
                        + m_tag.group(1)
                        + json.dumps(prep_obj, ensure_ascii=False)
                        + m_tag.group(3)
                        + trimmed[m_tag.end() :]
                    )
            res = parser.parse_with_quarantine(eff_text)
            if not res["ok"]:
                return None, None, res["error_summary"] or "Invalid [SPRINT] capture file."
            blocks = res["blocks"]
            disallowed = [ch for ch in cls.DISALLOWED_SPRINT_LAUNCH_CHANNELS if blocks.get(ch)]
            if disallowed:
                return (
                    None,
                    None,
                    f"--sprint file must contain only a [SPRINT] block (found {', '.join(disallowed)}).",
                )
            if blocks.get("SPRINT_SEED"):
                return "seed", cls._finalize_launch_payload(blocks["SPRINT_SEED"][0], raw_inner_obj), None
            if blocks.get("SPRINT"):
                return "manifest", cls._finalize_launch_payload(blocks["SPRINT"][0], raw_inner_obj), None
            return None, None, "No [SPRINT] payload found in file."

        parsed_obj, j_err = parser.validator.validate_json_block(trimmed)
        if j_err is not None or not isinstance(parsed_obj, dict):
            return None, None, j_err or "Sprint file must be a JSON object or [SPRINT] block."
        prep_obj, p_err = cls._prepare_and_enrich_sprint_dict(parsed_obj)
        if p_err is not None or prep_obj is None:
            return None, None, p_err
        norm_json = json.dumps(prep_obj, ensure_ascii=False)

        if cls.is_batchless_sprint_object(prep_obj):
            seed, s_err = seed_validator(parser.paths, parser.validator, norm_json)
            if s_err is not None or seed is None:
                return None, None, s_err or "Invalid Stage-0 [SPRINT] seed."
            return "seed", cls._finalize_launch_payload(seed, parsed_obj), None

        manifest, m_err = manifest_validator(parser.paths, parser.validator, norm_json)
        if m_err is not None or manifest is None:
            return None, None, m_err or "Invalid [SPRINT] manifest."
        return "manifest", cls._finalize_launch_payload(manifest, parsed_obj), None

    @classmethod
    def write_pending_sprint_launch(
        cls,
        paths: WorkspacePaths,
        kind: str,
        payload: Dict[str, Any],
        source_file: str = "cli",
    ) -> Dict[str, Any]:
        """Atomically write tasks/data/pending_sprint_launch.json and return record."""
        if kind not in ("seed", "manifest"):
            raise ValueError(f"Unsupported sprint launch kind: {kind!r}")
        now_dt = datetime.datetime.now()
        created_at = now_dt.isoformat(timespec="seconds")
        sprint_id = str(payload.get("sprint_id") or "").strip()
        clean_sid = cls._clean_slug_token(sprint_id, "sp")
        digest_src = f"{sprint_id}:{created_at}:{now_dt.timestamp()}"
        short_hash = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:8]
        launch_id = f"launch-{clean_sid[:16]}-{short_hash}"
        display_name = str(payload.get("name") or payload.get("title") or "").strip()

        record: Dict[str, Any] = {
            "launch_id": launch_id,
            "created_at": created_at,
            "source_file": str(source_file or "cli"),
            "kind": kind,
            "sprint_id": sprint_id,
            "name": display_name,
            "title": str(payload.get("title") or display_name),
            "data_only": cls.is_data_only_launch_payload(payload),
            "pack_name": cls.format_short_pack_name(sprint_id=sprint_id or "sp"),
            "payload": payload,
        }
        out_path = paths.pending_sprint_launch_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = out_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(out_path)
        return record

    @classmethod
    def is_candidate_download(cls, filename: str) -> bool:
        """Return True if filename matches Gemini's one-click code download naming."""
        low = filename.lower()
        if low.endswith((".done", ".bak", ".quarantined")):
            return False
        ext = next((e for e in cls.VALID_EXTS if low.endswith(e)), None)
        if not ext:
            return False
        stem = low[: -len(ext)].strip()
        for pref in ("gemini-code", "gemini_code", "gemini code", "code"):
            if stem == pref:
                return True
            if stem.startswith(pref):
                tail = stem[len(pref) :].strip(" -_()")
                if tail.isdigit():
                    return True
                cleaned = (
                    tail.replace("(", " ").replace(")", " ").replace("-", " ").replace("_", " ")
                )
                if cleaned and all(part.isdigit() for part in cleaned.split()):
                    return True
        return False

    @classmethod
    def find_newest_download(
        cls, downloads_dir: Path, watermark_mtime: float = 0.0, max_age_hours: float = 168.0
    ) -> Optional[Path]:
        """Locate newest unprocessed Gemini download file newer than watermark_mtime."""
        now_ts = datetime.datetime.now().timestamp()
        cutoff = now_ts - (max_age_hours * 3600.0)
        candidates: List[Tuple[int, float, Path]] = []
        seen: Set[Path] = set()

        for directory in (downloads_dir, Path.home()):
            if not directory.exists():
                continue
            try:
                entries = list(directory.iterdir())
            except OSError:
                continue
            for item in entries:
                if item in seen or not item.is_file() or not cls.is_candidate_download(item.name):
                    continue
                seen.add(item)
                st = item.stat()
                if st.st_mtime < cutoff or st.st_mtime <= watermark_mtime:
                    continue
                prio = 1 if item.name.lower().startswith("gemini") else 0
                candidates.append((prio, st.st_mtime, item))

        if not candidates:
            return None
        candidates.sort(key=lambda x: (x[1], x[0]), reverse=True)
        return candidates[0][2]
