"""HTTP route handlers for Gemini model catalog ingestion and drift status."""

from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
from .ModelCatalogDriftVerifier import ModelCatalogDriftVerifier
from .WorkspacePaths import WorkspacePaths


class BridgeRequestRouter:
    """Dispatches /model-catalog POST and GET endpoints for companion bridge."""

    SUPPORTED_POST_ROUTES = ("/model-catalog",)
    SUPPORTED_GET_ROUTES = ("/model-catalog", "/model-catalog/drift")

    @classmethod
    def record_model_catalog(
        cls, paths: WorkspacePaths, body: Any
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate, persist, and drift-check a discovered per-slot model catalog."""
        if not isinstance(body, Mapping):
            return 400, {"ok": False, "error": "Model catalog payload must be a JSON object."}
        snap_src = body.get("snapshot") if isinstance(body.get("snapshot"), Mapping) else body
        models = snap_src.get("models")
        if not isinstance(models, list) or not models:
            return 400, {"ok": False, "error": "Model catalog payload requires non-empty 'models' list."}
        raw_slot = snap_src.get(
            "accountSlot",
            snap_src.get("account_slot", body.get("accountSlot", body.get("account_slot"))),
        )
        scope_hint = str(
            snap_src.get("url")
            or body.get("url")
            or body.get("chat_scope")
            or ""
        )
        slot_key = BridgeRuntimeCoordinator._normalize_account_slot(raw_slot, scope_hint) or "0"
        verifier = ModelCatalogDriftVerifier(projects_root=paths.projects_root)
        saved = verifier.record_slot_snapshot(dict(snap_src), account_slot=slot_key)
        drift_report = verifier.verify_snapshot(saved, account_slot=slot_key)
        return 200, {
            "ok": True,
            "account_slot": saved["account_slot"],
            "snapshot": saved,
            "catalog_drift": drift_report,
        }

    @classmethod
    def get_model_catalog_payload(
        cls,
        paths: WorkspacePaths,
        qs: Optional[Mapping[str, Sequence[str]]] = None,
    ) -> Dict[str, Any]:
        """Return cached per-slot discovered catalogs and drift summary."""
        verifier = ModelCatalogDriftVerifier(projects_root=paths.projects_root)
        cache = verifier.load_discovered_cache()
        drift = verifier.verify_all_cached_slots()
        query = qs or {}
        raw_slot = (query.get("account_slot") or [None])[0]
        raw_scope = (query.get("chat_scope") or [None])[0]
        slot_key = BridgeRuntimeCoordinator._normalize_account_slot(raw_slot, raw_scope)
        payload: Dict[str, Any] = {
            "ok": True,
            "discovered_catalog": cache,
            "catalog_drift": drift,
        }
        if slot_key is not None:
            payload["account_slot"] = int(slot_key)
            payload["slot_snapshot"] = cache.get("slots", {}).get(slot_key)
            payload["slot_drift"] = drift.get("slots", {}).get(slot_key)
        return payload

    @classmethod
    def handle_post_route(
        cls, handler: Any, path: str, body: Any, origin: str = ""
    ) -> bool:
        """Handle POST /model-catalog on handler and return True when matched."""
        clean_path = str(path or "").split("?", 1)[0].rstrip("/") or "/"
        if clean_path not in cls.SUPPORTED_POST_ROUTES:
            return False
        code, payload = cls.record_model_catalog(handler.paths, body)
        handler._send_json(code, payload, origin)
        return True

    @classmethod
    def handle_get_route(
        cls,
        handler: Any,
        path: str,
        qs: Optional[Mapping[str, Sequence[str]]] = None,
        origin: str = "",
    ) -> bool:
        """Handle GET /model-catalog and /model-catalog/drift on handler."""
        clean_path = str(path or "").split("?", 1)[0].rstrip("/") or "/"
        if clean_path not in cls.SUPPORTED_GET_ROUTES:
            return False
        payload = cls.get_model_catalog_payload(handler.paths, qs)
        handler._send_json(200, payload, origin)
        return True
