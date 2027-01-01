"""Stdlib-only YAML frontmatter codec and bucket resolver for work cards."""

import hashlib
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


class WorkCardCodec:
    """Parses, serializes, routes, and hashes lossless Markdown work cards."""

    FIELD_ORDER: Tuple[str, ...] = (
        "id",
        "title",
        "status",
        "priority",
        "modality",
        "target_projects",
        "after",
        "split_sha256",
    )
    LIST_FIELDS: Tuple[str, ...] = ("target_projects", "after")
    DEFAULT_STATUS: str = "ready"
    DEFAULT_PRIORITY: str = "P2"
    DEFAULT_MODALITY: str = "sprint"

    PROJECT_ALIASES: Dict[str, str] = {
        "todo": "tasks",
        "common": "core",
        "gemx": "chatx",
        "chelax": "chatx",
        "compactorx": "chatx",
        "rfq": "mail",
        "audiox": "audio",
        "hays75": "hays",
        "metamedia": "media",
        "metafin": "finance",
        "metalearn": "learn",
        "metanode": "node",
        "metafood": "food",
    }

    _SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    _SAFE_PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
    _YAML_RESERVED = frozenset(
        {"true", "false", "yes", "no", "on", "off", "null", "none", "~"}
    )
    _YAML_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
    _YAML_SPECIAL_CHARS = set(":#[]{}&*!|>'\"%@`,?")

    @staticmethod
    def normalizeLf(text: str) -> str:
        """Convert CRLF and lone CR line endings to canonical LF."""
        return str(text or "").replace("\r\n", "\n").replace("\r", "\n")

    @classmethod
    def computeSha256(cls, text: str) -> str:
        """Return 64-char lowercase hex SHA-256 of LF-normalized UTF-8 text."""
        norm = cls.normalizeLf(text)
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    @classmethod
    def normalizeId(cls, raw_id: str) -> str:
        """Validate and normalize a safe work-card identifier token."""
        clean = str(raw_id or "").strip()
        if not clean or ".." in clean or not cls._SAFE_ID_RE.match(clean):
            raise ValueError(f"Invalid work card id: {raw_id!r}")
        return clean

    @classmethod
    def normalizeProject(cls, raw_project: str) -> str:
        """Normalize a project slug and map legacy aliases to canonical names."""
        token = str(raw_project or "").strip().lower()
        if not token:
            return ""
        mapped = cls.PROJECT_ALIASES.get(token, token)
        if not cls._SAFE_PROJECT_RE.match(mapped):
            raise ValueError(f"Invalid target project slug: {raw_project!r}")
        return mapped

    @classmethod
    def normalizeProjects(
        cls, raw_projects: Optional[Sequence[str] | str]
    ) -> List[str]:
        """Normalize and deduplicate project slugs while preserving order."""
        if raw_projects is None:
            return []
        if isinstance(raw_projects, str):
            items: Sequence[str] = [p for p in re.split(r"[,;\s]+", raw_projects)]
        else:
            items = raw_projects
        out: List[str] = []
        seen = set()
        for raw in items:
            slug = cls.normalizeProject(str(raw or ""))
            if slug and slug not in seen:
                seen.add(slug)
                out.append(slug)
        return out

    @classmethod
    def normalizeDeps(cls, raw_after: Optional[Sequence[str] | str]) -> List[str]:
        """Normalize and deduplicate prerequisite work IDs in order."""
        if raw_after is None:
            return []
        if isinstance(raw_after, str):
            items: Sequence[str] = [p for p in re.split(r"[,;\s]+", raw_after)]
        else:
            items = raw_after
        out: List[str] = []
        seen = set()
        for raw in items:
            tok = str(raw or "").strip()
            if not tok or tok.lower() in ("none", "n/a", "-"):
                continue
            clean = cls.normalizeId(tok)
            if clean not in seen:
                seen.add(clean)
                out.append(clean)
        return out

    @classmethod
    def normalizeMeta(cls, raw_meta: Mapping[str, Any]) -> Dict[str, Any]:
        """Normalize work card frontmatter fields into canonical types."""
        work_id = cls.normalizeId(str(raw_meta.get("id", "")))
        title = str(raw_meta.get("title") or work_id).strip()
        status = str(raw_meta.get("status") or cls.DEFAULT_STATUS).strip().lower()
        priority = str(raw_meta.get("priority") or cls.DEFAULT_PRIORITY).strip()
        if priority.lower() in ("p0", "p1", "p2", "p3", "p4"):
            priority = priority.upper()
        modality = str(
            raw_meta.get("modality") or cls.DEFAULT_MODALITY
        ).strip().lower()
        projects = cls.normalizeProjects(raw_meta.get("target_projects"))
        after = cls.normalizeDeps(raw_meta.get("after"))

        out: Dict[str, Any] = {
            "id": work_id,
            "title": title,
            "status": status,
            "priority": priority,
            "modality": modality,
            "target_projects": projects,
            "after": after,
        }
        split_sha = str(raw_meta.get("split_sha256") or "").strip().lower()
        if split_sha:
            out["split_sha256"] = split_sha
        for key, val in raw_meta.items():
            if key not in out and val is not None:
                out[str(key)] = val
        return out

    @classmethod
    def resolveBucketRelPath(
        cls, work_id: str, target_projects: Optional[Sequence[str] | str] = ()
    ) -> str:
        """Resolve canonical active/<project|general>/<ID>.md relative path."""
        clean_id = cls.normalizeId(work_id)
        projects = cls.normalizeProjects(target_projects)
        bucket = projects[0] if len(projects) == 1 else "general"
        return f"active/{bucket}/{clean_id}.md"

    @classmethod
    def _formatScalar(cls, value: Any) -> str:
        """Format a single YAML scalar string with safe double-quoting."""
        text = str(value if value is not None else "")
        needs_quote = (
            not text
            or text != text.strip()
            or "\n" in text
            or "\r" in text
            or text.lower() in cls._YAML_RESERVED
            or bool(cls._YAML_NUM_RE.match(text))
            or any(ch in cls._YAML_SPECIAL_CHARS for ch in text)
            or text.startswith("-")
        )
        if not needs_quote:
            return text
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'

    @classmethod
    def renderFrontmatter(cls, meta: Mapping[str, Any]) -> str:
        """Serialize normalized metadata dictionary into YAML frontmatter."""
        norm = cls.normalizeMeta(meta)
        keys = [k for k in cls.FIELD_ORDER if k in norm]
        keys.extend(k for k in norm if k not in keys)
        lines: List[str] = ["---"]
        for key in keys:
            val = norm[key]
            if isinstance(val, (list, tuple)):
                if not val:
                    lines.append(f"{key}: []")
                else:
                    lines.append(f"{key}:")
                    for item in val:
                        lines.append(f"  - {cls._formatScalar(item)}")
            else:
                lines.append(f"{key}: {cls._formatScalar(val)}")
        lines.append("---")
        return "\n".join(lines) + "\n"

    @classmethod
    def computeCardHash(cls, meta: Mapping[str, Any], body: str) -> str:
        """Hash canonical frontmatter (excluding split_sha256) plus body."""
        clean_meta = {k: v for k, v in meta.items() if k != "split_sha256"}
        fm = cls.renderFrontmatter(clean_meta)
        body_lf = cls.normalizeLf(body)
        return cls.computeSha256(f"{fm}\n{body_lf}" if body_lf else fm)

    @classmethod
    def renderCard(
        cls,
        meta: Mapping[str, Any],
        body: str,
        include_split_sha: bool = False,
    ) -> str:
        """Render YAML frontmatter plus verbatim LF-normalized body prose."""
        norm = cls.normalizeMeta(meta)
        if include_split_sha:
            norm["split_sha256"] = cls.computeCardHash(norm, body)
        fm = cls.renderFrontmatter(norm)
        body_lf = cls.normalizeLf(body)
        if not body_lf:
            return fm
        return f"{fm}\n{body_lf}"

    @classmethod
    def _parseScalar(cls, raw: str) -> str:
        """Decode a single YAML scalar token (quoted or plain)."""
        val = raw.strip()
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            inner = val[1:-1]
            return cls._unescapeDoubleQuoted(inner)
        if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
            return val[1:-1].replace("''", "'")
        return val

    @staticmethod
    def _unescapeDoubleQuoted(text: str) -> str:
        """Decode common backslash escapes inside double-quoted YAML strings."""
        out: List[str] = []
        idx = 0
        limit = len(text)
        escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
        while idx < limit:
            ch = text[idx]
            if ch == "\\" and idx + 1 < limit and text[idx + 1] in escapes:
                out.append(escapes[text[idx + 1]])
                idx += 2
            else:
                out.append(ch)
                idx += 1
        return "".join(out)

    @classmethod
    def _parseInlineList(cls, raw: str) -> List[str]:
        """Parse a YAML inline flow list like [a, "b, c"] into strings."""
        inner = raw.strip()[1:-1].strip()
        if not inner:
            return []
        items: List[str] = []
        buf: List[str] = []
        quote: Optional[str] = None
        escaped = False
        for ch in inner:
            if escaped:
                buf.append(ch)
                escaped = False
                continue
            if ch == "\\" and quote == '"':
                buf.append(ch)
                escaped = True
                continue
            if quote is not None:
                buf.append(ch)
                if ch == quote:
                    quote = None
                continue
            if ch in ('"', "'"):
                quote = ch
                buf.append(ch)
            elif ch == ",":
                items.append(cls._parseScalar("".join(buf)))
                buf = []
            else:
                buf.append(ch)
        if buf:
            items.append(cls._parseScalar("".join(buf)))
        return items

    @classmethod
    def _parseYamlLines(cls, fm_lines: Sequence[str]) -> Dict[str, Any]:
        """Parse simple top-level YAML key/value and list lines into a dict."""
        data: Dict[str, Any] = {}
        active_list_key: Optional[str] = None
        for line in fm_lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if active_list_key is not None and re.match(r"^\s*-\s*", line):
                item_raw = re.sub(r"^\s*-\s*", "", line, count=1)
                data[active_list_key].append(cls._parseScalar(item_raw))
                continue
            active_list_key = None
            if ":" not in line:
                raise ValueError(f"Malformed frontmatter line: {line!r}")
            key_raw, val_raw = line.split(":", 1)
            key = key_raw.strip()
            val = val_raw.strip()
            if not key:
                raise ValueError(f"Empty frontmatter key in line: {line!r}")
            if not val:
                data[key] = []
                active_list_key = key
            elif val.startswith("[") and val.endswith("]"):
                data[key] = cls._parseInlineList(val)
            else:
                data[key] = cls._parseScalar(val)
        return data

    @classmethod
    def parseCard(cls, raw_text: str) -> Tuple[Dict[str, Any], str]:
        """Parse leading YAML frontmatter and return (meta, verbatim_body)."""
        norm = cls.normalizeLf(raw_text)
        if not norm.startswith("---\n"):
            return {}, norm
        lines = norm.split("\n")
        close_idx: Optional[int] = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() in ("---", "..."):
                close_idx = idx
                break
        if close_idx is None:
            return {}, norm
        meta = cls._parseYamlLines(lines[1:close_idx])
        body_lines = lines[close_idx + 1 :]
        body = "\n".join(body_lines)
        if body.startswith("\n"):
            body = body[1:]
        return meta, body
