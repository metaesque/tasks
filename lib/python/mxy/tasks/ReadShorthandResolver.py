"""Expands @transcript and @sprint Mode B [READ] shorthands inside PROJECTS_ROOT."""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .ChatAliasStore import ChatAliasStore
from .GeminiChatArchiveService import GeminiChatArchiveService
from .WorkspacePaths import WorkspacePaths


class ReadShorthandResolver:
    """Resolves @transcript:<id|alias|latest> and @sprint:<id> read shorthands."""

    SHORTHAND_RE = re.compile(
        r"^@(transcript|sprint):([^\s#]+)(?:#(.+))?$", re.IGNORECASE
    )
    SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
    CHAT_URL_RE = re.compile(r"/app/([A-Za-z0-9_-]{3,128})")
    INLINE_READ_RE = re.compile(
        r"^(\s*\[READ\]\s+)(@(?:transcript|sprint):.+)$", re.IGNORECASE
    )
    TRANSCRIPT_DIRS = (
        "tasks/data/chat_archives",
        "tasks/data/transcripts",
        "qs/data/takeout/gemini/digests",
        "qs/data/takeout/gemini/mirrors",
        "qs/data/takeout/gemini/chats",
        "qs/data/gemini_chats",
    )
    TRANSCRIPT_EXTS = (".md", ".txt", ".json")
    ARCHIVE_METHODS = (
        "resolve_transcript_path",
        "materialize_chat_digest",
        "resolve_chat_shorthand",
        "expand_chat_shorthand",
    )

    @classmethod
    def is_shorthand(cls, raw_spec: str) -> bool:
        """Return True when raw_spec starts with @transcript: or @sprint:."""
        tok = str(raw_spec or "").strip().strip("`").strip("'").strip('"').strip()
        low = tok.lower()
        return low.startswith("@transcript:") or low.startswith("@sprint:")

    @classmethod
    def parse_shorthand(
        cls, raw_spec: str
    ) -> Tuple[Optional[Tuple[str, str, Optional[str]]], Optional[str]]:
        """Parse @transcript/@sprint shorthand into (kind, selector, slice_spec)."""
        tok = str(raw_spec or "").strip().strip("`").strip("'").strip('"').strip()
        if not cls.is_shorthand(tok):
            return None, None
        m = cls.SHORTHAND_RE.match(tok)
        if m is None:
            return None, (
                f"Malformed read shorthand {raw_spec!r}; expected "
                "@transcript:<chat_id|alias|latest>[#slice] or @sprint:<sprint_id>[#slice]."
            )
        kind = m.group(1).lower()
        selector = m.group(2).strip()
        slice_spec = m.group(3).strip() if m.group(3) else None
        if ".." in selector or not cls.SAFE_TOKEN_RE.match(selector):
            return None, f"Unsafe @{kind} selector {selector!r} in [READ]."
        return (kind, selector, slice_spec), None

    @staticmethod
    def _validate_safe_existing_file(
        paths: WorkspacePaths, candidate: Path
    ) -> Optional[Path]:
        """Confirm candidate is an existing file strictly inside PROJECTS_ROOT."""
        try:
            root = paths.projects_root.resolve()
            resolved = candidate.resolve()
            rel = resolved.relative_to(root).as_posix()
        except (OSError, ValueError):
            return None
        safe_p, err = paths.resolve_safe_file_target(rel)
        if err is not None or safe_p is None or not safe_p.is_file():
            return None
        return safe_p

    @classmethod
    def _extract_alias_chat_id(cls, entry: Any) -> Optional[str]:
        """Extract a safe chat_id from a string or dict alias record."""
        raw_val: Optional[str] = None
        if isinstance(entry, str):
            raw_val = entry.strip()
        elif isinstance(entry, dict):
            for key in ("chat_id", "chatId", "id", "target_chat_id", "url"):
                val = entry.get(key)
                if isinstance(val, str) and val.strip():
                    raw_val = val.strip()
                    break
        if not raw_val:
            return None
        url_m = cls.CHAT_URL_RE.search(raw_val)
        if url_m is not None:
            raw_val = url_m.group(1)
        if ".." in raw_val or not cls.SAFE_TOKEN_RE.match(raw_val):
            return None
        return raw_val

    @classmethod
    def resolve_alias(
        cls, paths: WorkspacePaths, selector: str, alias_store: Any = None
    ) -> str:
        """Resolve symbolic chat alias via chat_aliases.json or return selector."""
        if selector.lower() == "latest":
            return "latest"
        store = alias_store or ChatAliasStore
        aliases_path = paths.projects_root / "tasks" / "data" / "chat_aliases.json"
        if hasattr(store, "aliasesPath") and callable(store.aliasesPath):
            try:
                cand = store.aliasesPath(paths)
                if isinstance(cand, (str, Path)):
                    aliases_path = Path(cand)
            except (TypeError, AttributeError):
                pass
        if not aliases_path.is_file():
            return selector
        try:
            payload = json.loads(aliases_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return selector
        if not isinstance(payload, dict):
            return selector
        mapping: Dict[str, Any] = (
            payload["aliases"] if isinstance(payload.get("aliases"), dict) else payload
        )
        matched = mapping.get(selector)
        if matched is None:
            low_sel = selector.lower()
            for key, val in mapping.items():
                if isinstance(key, str) and key.lower() == low_sel:
                    matched = val
                    break
        resolved = cls._extract_alias_chat_id(matched)
        return resolved or selector

    @classmethod
    def _coerce_service_path(
        cls, paths: WorkspacePaths, result: Any
    ) -> Optional[Path]:
        """Coerce an archive service return value into a safe existing Path."""
        cand: Any = result
        if isinstance(result, tuple) and len(result) >= 1:
            cand = result[0]
        elif isinstance(result, list) and result:
            cand = result[0]
        elif isinstance(result, dict):
            for key in ("rel_path", "path", "digest_path", "transcript_path", "file"):
                if result.get(key):
                    cand = result[key]
                    break
            else:
                return None
        if not isinstance(cand, (str, Path)) or not str(cand).strip():
            return None
        raw_p = Path(str(cand).strip())
        full_p = raw_p if raw_p.is_absolute() else (paths.projects_root / raw_p)
        return cls._validate_safe_existing_file(paths, full_p)

    @classmethod
    def _try_archive_service(
        cls, paths: WorkspacePaths, chat_id: str, archive_svc: Any = None
    ) -> Optional[Path]:
        """Attempt to materialize or locate a transcript via GeminiChatArchiveService."""
        svc = archive_svc or GeminiChatArchiveService
        for meth_name in cls.ARCHIVE_METHODS:
            fn = getattr(svc, meth_name, None)
            if not callable(fn):
                continue
            arg = f"@chat:{chat_id}" if "shorthand" in meth_name else chat_id
            for call_args in ((paths, arg), (arg,)):
                try:
                    res = fn(*call_args)
                except TypeError:
                    continue
                except Exception:
                    break
                safe_p = cls._coerce_service_path(paths, res)
                if safe_p is not None:
                    return safe_p
                break
        return None

    @classmethod
    def _locate_transcript_on_disk(
        cls, paths: WorkspacePaths, chat_id: str
    ) -> Optional[Path]:
        """Search known workspace archive directories for a chat digest or transcript."""
        candidates: List[Tuple[int, float, Path]] = []
        low_id = chat_id.lower()
        is_latest = low_id == "latest"
        for rel_dir in cls.TRANSCRIPT_DIRS:
            base = paths.projects_root / rel_dir
            if not base.is_dir():
                continue
            for item in base.rglob("*"):
                if not item.is_file() or item.suffix.lower() not in cls.TRANSCRIPT_EXTS:
                    continue
                safe_p = cls._validate_safe_existing_file(paths, item)
                if safe_p is None:
                    continue
                try:
                    mtime = safe_p.stat().st_mtime
                except OSError:
                    continue
                ext_rank = 2 if safe_p.suffix.lower() == ".md" else 1
                if is_latest:
                    candidates.append((ext_rank, mtime, safe_p))
                    continue
                stem = safe_p.stem.lower()
                parent_name = safe_p.parent.name.lower()
                if stem in (low_id, f"{low_id}_digest", f"{low_id}_transcript"):
                    candidates.append((4 + ext_rank, mtime, safe_p))
                elif low_id in stem or parent_name == low_id:
                    candidates.append((ext_rank, mtime, safe_p))
        if not candidates:
            return None
        candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return candidates[0][2]

    @classmethod
    def resolve_transcript(
        cls,
        paths: WorkspacePaths,
        selector: str,
        alias_store: Any = None,
        archive_svc: Any = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Resolve @transcript:<chat_id|alias|latest> to a workspace-relative path."""
        resolved_id = cls.resolve_alias(paths, selector, alias_store=alias_store)
        found = cls._try_archive_service(paths, resolved_id, archive_svc=archive_svc)
        if found is None:
            found = cls._locate_transcript_on_disk(paths, resolved_id)
        if found is None:
            return None, (
                f"Transcript shorthand '@transcript:{selector}' "
                f"(resolved='{resolved_id}') could not be located inside PROJECTS_ROOT."
            )
        return paths.format_rel(found), None

    @classmethod
    def _resolve_active_sprint(
        cls, paths: WorkspacePaths, sprints_dir: Path, mode: str
    ) -> Optional[Path]:
        """Resolve active or latest sprint ledger inside tasks/data/sprints/."""
        index_names = ("active_index.json", "active.json", "index.json")
        for idx_name in index_names:
            idx_path = sprints_dir / idx_name
            safe_idx = cls._validate_safe_existing_file(paths, idx_path)
            if safe_idx is None:
                continue
            try:
                data = json.loads(safe_idx.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict):
                for key in ("active_sprint_id", "sprint_id", "active"):
                    sid = data.get(key)
                    if isinstance(sid, str) and cls.SAFE_TOKEN_RE.match(sid.strip()):
                        cand = cls._validate_safe_existing_file(
                            paths, sprints_dir / f"{sid.strip()}.json"
                        )
                        if cand is not None:
                            return cand
            if mode == "active":
                return safe_idx
        ledgers: List[Tuple[float, Path]] = []
        for item in sprints_dir.glob("*.json"):
            if item.name in index_names:
                continue
            safe_p = cls._validate_safe_existing_file(paths, item)
            if safe_p is not None:
                ledgers.append((safe_p.stat().st_mtime, safe_p))
        if not ledgers:
            return None
        ledgers.sort(key=lambda row: row[0], reverse=True)
        return ledgers[0][1]

    @classmethod
    def resolve_sprint(
        cls, paths: WorkspacePaths, sprint_id: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Resolve @sprint:<sprint_id|active|latest> to a workspace-relative path."""
        sprints_dir = paths.projects_root / "tasks" / "data" / "sprints"
        if not sprints_dir.is_dir():
            return None, f"Sprint shorthand '@sprint:{sprint_id}' not found under tasks/data/sprints/."
        low_id = sprint_id.lower()
        found: Optional[Path] = None
        if low_id in ("active", "latest"):
            found = cls._resolve_active_sprint(paths, sprints_dir, low_id)
        else:
            candidates = [
                sprints_dir / f"{sprint_id}.json",
                sprints_dir / sprint_id,
                sprints_dir / sprint_id / "ledger.json",
                sprints_dir / sprint_id / "sprint.json",
            ]
            for cand in candidates:
                found = cls._validate_safe_existing_file(paths, cand)
                if found is not None:
                    break
        if found is None:
            return None, f"Sprint shorthand '@sprint:{sprint_id}' not found under tasks/data/sprints/."
        return paths.format_rel(found), None

    @classmethod
    def expand_shorthand(
        cls,
        paths: WorkspacePaths,
        raw_spec: str,
        alias_store: Any = None,
        archive_svc: Any = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Expand @transcript or @sprint spec while preserving optional #slice."""
        parsed, err = cls.parse_shorthand(raw_spec)
        if err is not None:
            return None, err
        if parsed is None:
            return raw_spec, None
        kind, selector, slice_spec = parsed
        if kind == "transcript":
            rel_path, res_err = cls.resolve_transcript(
                paths, selector, alias_store=alias_store, archive_svc=archive_svc
            )
        else:
            rel_path, res_err = cls.resolve_sprint(paths, selector)
        if res_err is not None or rel_path is None:
            return None, res_err or f"Unable to resolve {raw_spec!r}."
        return f"{rel_path}#{slice_spec}" if slice_spec else rel_path, None

    @classmethod
    def expand_raw_text(
        cls,
        paths: WorkspacePaths,
        raw_text: str,
        alias_store: Any = None,
        archive_svc: Any = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Expand @transcript and @sprint lines inside raw [READ] directive text."""
        out_lines: List[str] = []
        for line in str(raw_text or "").splitlines():
            inline_m = cls.INLINE_READ_RE.match(line)
            if inline_m is not None:
                expanded, err = cls.expand_shorthand(
                    paths, inline_m.group(2), alias_store=alias_store, archive_svc=archive_svc
                )
                if err is not None or expanded is None:
                    return None, err
                out_lines.append(f"{inline_m.group(1)}{expanded}")
                continue
            stripped = line.strip()
            if cls.is_shorthand(stripped):
                expanded, err = cls.expand_shorthand(
                    paths, stripped, alias_store=alias_store, archive_svc=archive_svc
                )
                if err is not None or expanded is None:
                    return None, err
                out_lines.append(expanded)
                continue
            out_lines.append(line)
        return "\n".join(out_lines), None
