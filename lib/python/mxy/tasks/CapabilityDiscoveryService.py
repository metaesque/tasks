"""Dynamic capability discovery across optional sibling repos and host OS adapters."""

from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class CapabilityDiscoveryService:
    """Probes installed optional sibling repos and cross-OS runtime capabilities."""

    SIBLING_SPECS: Tuple[Dict[str, Any], ...] = (
        {
            "id": "qs",
            "aliases": ("qs",),
            "markers": ("lib/python/mxy/qs", "data"),
            "features": ("chat_archive", "chat_shorthand", "memory_compile"),
            "fallback": "Archive routes return 503 and @chat catalog entries resolve empty.",
        },
        {
            "id": "mail",
            "aliases": ("mail", "rfq", "metacomm"),
            "markers": ("lib/python/mxy/mail", "bin"),
            "features": ("rfq_sync", "rfq_draft", "contact_upsert"),
            "fallback": "RFQ contact forwarding and --draft staging skip when absent.",
        },
        {
            "id": "audio",
            "aliases": ("audio", "audiox", "metaudio"),
            "markers": ("lib/python/mxy/audio", "manifest.json"),
            "features": ("audio_bridge", "ffmpeg_chunking", "transcript_harvest"),
            "fallback": "Audio companion routes remain optional on port 8765.",
        },
        {
            "id": "hcip",
            "aliases": ("hcip",),
            "markers": ("lib/python/mxy/hcip", "data"),
            "features": ("domain_specs", "site_cad", "yt_transcripts"),
            "fallback": "Generic workspace presets remain active without HCIP specs.",
        },
    )

    def __init__(
        self,
        paths: WorkspacePaths,
        os_adapter: Optional[OsPlatformAdapter] = None,
        sandbox_bin: Optional[Path] = None,
    ) -> None:
        """Bind WorkspacePaths, optional OsPlatformAdapter, and Seatbelt binary path."""
        self.paths = paths
        self.os_adapter = os_adapter or OsPlatformAdapter()
        self.sandbox_bin = (
            sandbox_bin if sandbox_bin is not None else ProbeRunner.DEFAULT_SANDBOX_BIN
        )

    def _probe_spec(self, spec: Mapping[str, Any]) -> Dict[str, Any]:
        """Inspect one sibling repo specification under projects_root."""
        root = self.paths.projects_root
        aliases = [str(a) for a in (spec.get("aliases") or ())]
        markers = [str(m) for m in (spec.get("markers") or ())]
        features = [str(f) for f in (spec.get("features") or ())]

        matched_slug: Optional[str] = None
        has_py_pkg = False
        for alias in aliases:
            cand = root / alias
            if not cand.is_dir():
                continue
            if any((cand / m).exists() for m in markers) or (cand / "lib").is_dir():
                matched_slug = alias
                has_py_pkg = (cand / "lib" / "python" / "mxy" / alias).is_dir() or (
                    cand / "lib" / "python" / "mxy" / str(spec["id"])
                ).is_dir()
                break

        installed = matched_slug is not None
        return {
            "id": str(spec["id"]),
            "installed": installed,
            "slug": matched_slug,
            "aliases": aliases,
            "python_package": has_py_pkg,
            "features": features if installed else [],
            "declared_features": features,
            "fallback": str(spec.get("fallback") or ""),
        }

    def probe_sibling(self, name_or_alias: str) -> Dict[str, Any]:
        """Probe a single optional sibling repo by canonical ID or alias."""
        needle = str(name_or_alias or "").strip().lower()
        for spec in self.SIBLING_SPECS:
            aliases_low = [str(a).lower() for a in spec["aliases"]]
            if needle == str(spec["id"]).lower() or needle in aliases_low:
                return self._probe_spec(spec)
        cand = self.paths.projects_root / needle
        installed = bool(needle) and cand.is_dir() and (cand / "lib").is_dir()
        return {
            "id": needle,
            "installed": installed,
            "slug": needle if installed else None,
            "aliases": [needle] if needle else [],
            "python_package": (cand / "lib" / "python").is_dir() if installed else False,
            "features": [],
            "declared_features": [],
            "fallback": "Optional sibling repository.",
        }

    def is_sibling_available(self, name_or_alias: str) -> bool:
        """Return True when canonical sibling or alias is installed in projects_root."""
        return bool(self.probe_sibling(name_or_alias).get("installed"))

    def discover(
        self,
        bridge_version: Optional[str] = None,
        seatbelt_can_apply_fn: Optional[Callable[[], bool]] = None,
        seatbelt_inherited_fn: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """Build JSON-serializable host OS and optional sibling capability map."""
        can_sb = seatbelt_can_apply_fn or (
            lambda: ProbeRunner.can_apply_seatbelt(self.sandbox_bin)
        )
        inh_sb = seatbelt_inherited_fn or (
            lambda: ProbeRunner.is_inherited_seatbelt_jail(self.sandbox_bin)
        )
        platform_caps = self.os_adapter.describe_capabilities(
            seatbelt_can_apply_fn=can_sb,
            seatbelt_inherited_fn=inh_sb,
        )
        siblings: Dict[str, Dict[str, Any]] = {}
        alias_map: Dict[str, str] = {}
        feature_flags: Dict[str, bool] = {}

        for spec in self.SIBLING_SPECS:
            entry = self._probe_spec(spec)
            sid = entry["id"]
            siblings[sid] = entry
            for al in entry["aliases"]:
                alias_map[al] = sid
            for feat in entry["declared_features"]:
                feature_flags[feat] = bool(entry["installed"])

        formal = WorkspacePaths.discover_formal_projects(self.paths.projects_root)
        payload: Dict[str, Any] = {
            "ok": True,
            "service": "gemclaw-bridge",
            "formal_projects": formal,
            "platform": platform_caps,
            "siblings": siblings,
            "aliases": alias_map,
            "features": feature_flags,
        }
        if bridge_version:
            payload["version"] = str(bridge_version)
        return payload

    @classmethod
    def execute_request(
        cls,
        paths: WorkspacePaths,
        bridge_version: Optional[str] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute GET /capabilities and return (200, capabilities_payload)."""
        svc = cls(paths, os_adapter=os_adapter)
        return 200, svc.discover(bridge_version=bridge_version)
