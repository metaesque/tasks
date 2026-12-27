"""HTTP GET /prompts-catalog route listing named templates from config/prompts/."""

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .WorkspacePaths import WorkspacePaths


class BridgePromptsCatalogRoute:
    """Serves GET /prompts-catalog for HUD template browsing and insertion."""

    SUPPORTED_GET_ROUTES = ("/prompts-catalog",)
    MAX_SUMMARY_CHARS = 140
    TRUTHY_TOKENS = frozenset({"1", "true", "yes", "on"})
    FALSY_TOKENS = frozenset({"0", "false", "no", "off"})

    @classmethod
    def extractTemplateMeta(
        cls,
        paths: WorkspacePaths,
        file_path: Path,
        include_body: bool = False,
    ) -> Dict[str, Any]:
        """Extract HUD-ready metadata and optional body for one prompt file."""
        raw = file_path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        slug = file_path.stem
        title = cls._extractTitle(lines, slug)
        summary = cls._extractSummary(lines)
        entry: Dict[str, Any] = {
            "slug": slug,
            "name": file_path.name,
            "title": title,
            "rel_path": paths.format_rel(file_path),
            "bytes": len(raw.encode("utf-8")),
            "lines": len(lines),
            "summary": summary,
        }
        if include_body:
            entry["body"] = raw
        return entry

    @classmethod
    def buildCatalogPayload(
        cls,
        paths: WorkspacePaths,
        query_params: Optional[Mapping[str, Sequence[str]]] = None,
    ) -> Dict[str, Any]:
        """Build sorted GET /prompts-catalog JSON payload with optional filters."""
        qs = query_params or {}
        q_filter = cls._firstParam(qs, "q").lower()
        prefix_filter = cls._firstParam(qs, "prefix").lower()
        slug_filter = cls._firstParam(qs, "slug").lower()
        include_body = cls._resolveIncludeBody(qs, slug_filter)

        prompts_dir = paths.prompts_dir
        templates: List[Dict[str, Any]] = []
        if prompts_dir.is_dir():
            md_files = sorted(
                (p for p in prompts_dir.glob("*.md") if p.is_file()),
                key=lambda p: p.stem.lower(),
            )
            for md_path in md_files:
                slug_low = md_path.stem.lower()
                if slug_filter and slug_low != slug_filter:
                    continue
                if prefix_filter and not slug_low.startswith(prefix_filter):
                    continue
                meta = cls.extractTemplateMeta(
                    paths, md_path, include_body=include_body
                )
                if q_filter and not cls._matchesQuery(meta, q_filter):
                    continue
                templates.append(meta)

        return {
            "ok": True,
            "count": len(templates),
            "prompts_dir": paths.format_rel(prompts_dir),
            "templates": templates,
        }

    @classmethod
    def handleGetRoute(
        cls,
        handler: Any,
        route: str,
        query_params: Optional[Mapping[str, Sequence[str]]] = None,
        origin: str = "",
    ) -> bool:
        """Dispatch GET /prompts-catalog on HodoBridgeHandler."""
        clean = str(route or "").split("?", 1)[0].rstrip("/") or "/"
        if clean not in cls.SUPPORTED_GET_ROUTES:
            return False
        payload = cls.buildCatalogPayload(handler.paths, query_params)
        handler._send_json(200, payload, origin)
        return True

    @staticmethod
    def _firstParam(
        qs: Mapping[str, Sequence[str]], key: str
    ) -> str:
        """Return stripped first query parameter value for key, or ''."""
        vals = qs.get(key)
        if not vals:
            return ""
        return str(vals[0] or "").strip()

    @classmethod
    def _resolveIncludeBody(
        cls, qs: Mapping[str, Sequence[str]], slug_filter: str
    ) -> bool:
        """Determine whether response entries should include full template text."""
        raw_flag = cls._firstParam(qs, "include_body").lower()
        if raw_flag in cls.TRUTHY_TOKENS:
            return True
        if raw_flag in cls.FALSY_TOKENS:
            return False
        return bool(slug_filter)

    @staticmethod
    def _extractTitle(lines: Sequence[str], slug: str) -> str:
        """Extract first ATX heading text or derive a readable title from slug."""
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#"):
                heading = stripped.lstrip("#").strip()
                if heading:
                    return heading
        return slug.replace("_", " ").strip().title()

    @classmethod
    def _extractSummary(cls, lines: Sequence[str]) -> str:
        """Extract first non-heading, non-gear prose line bounded to 140 chars."""
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                continue
            clean = stripped.lstrip("-* ").strip()
            if clean:
                if len(clean) > cls.MAX_SUMMARY_CHARS:
                    return clean[: cls.MAX_SUMMARY_CHARS - 3].rstrip() + "..."
                return clean
        return ""

    @staticmethod
    def _matchesQuery(meta: Mapping[str, Any], q_lower: str) -> bool:
        """Return True when q_lower matches slug, title, or summary."""
        haystack = " ".join(
            str(meta.get(k, "")).lower() for k in ("slug", "title", "summary")
        )
        return q_lower in haystack

    handle_get_route = handleGetRoute
