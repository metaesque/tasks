"""Unit tests for mxy.tasks.BridgeRequestRouter model catalog and drift routes."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeRequestRouter import BridgeRequestRouter  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeRouterHandler:
    """Minimal HTTP handler stub recording _send_json responses."""

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths and initialize response capture list."""
        self.paths = paths
        self.sent: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(
        self, status_code: int, payload: Dict[str, Any], origin: str = ""
    ) -> None:
        """Record (status_code, payload, origin) tuple."""
        self.sent.append((status_code, payload, origin))


class TestBridgeRequestRouter(unittest.TestCase):
    """Verifies /model-catalog and /model-catalog/drift GET and POST routes."""

    def setUp(self) -> None:
        """Create isolated temp workspace with tracked model_tiers.json."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        src_tiers = PROJECTS_ROOT / "config" / "model_tiers.json"
        if src_tiers.is_file():
            shutil.copy2(src_tiers, self.root / "config" / "model_tiers.json")
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        """Clean up isolated temporary workspace directory."""
        self.tmp.cleanup()

    @staticmethod
    def _sample_models() -> List[Dict[str, Any]]:
        """Return representative Gemini picker model entries."""
        return [
            {"slug": "auto", "label": "Auto", "thinkingLevels": ["NONE"]},
            {
                "slug": "4-hydrogen",
                "label": "4 Hydrogen",
                "thinkingLevels": ["LOW", "MED", "HIGH"],
            },
            {
                "slug": "4-neon",
                "label": "4 Neon",
                "thinkingLevels": ["LOW", "MED", "HIGH"],
            },
            {
                "slug": "4-carbon",
                "label": "4 Carbon",
                "thinkingLevels": ["LOW", "MED", "HIGH"],
            },
        ]

    def test_record_model_catalog_valid_and_errors(self) -> None:
        """Validates payload shape, extracts /u/{N} slot, and checks drift."""
        c_bad, r_bad = BridgeRequestRouter.record_model_catalog(self.paths, ["bad"])
        self.assertEqual(c_bad, 400)
        self.assertFalse(r_bad["ok"])

        c_empty, r_empty = BridgeRequestRouter.record_model_catalog(
            self.paths, {"accountSlot": 0, "models": []}
        )
        self.assertEqual(c_empty, 400)
        self.assertFalse(r_empty["ok"])

        c_ok, r_ok = BridgeRequestRouter.record_model_catalog(
            self.paths,
            {
                "url": "https://gemini.google.com/u/2/app/chat_9",
                "snapshot": {"triggerLabel": "4 Neon", "models": self._sample_models()},
            },
        )
        self.assertEqual(c_ok, 200)
        self.assertTrue(r_ok["ok"])
        self.assertEqual(r_ok["account_slot"], 2)
        self.assertIn("catalog_drift", r_ok)
        self.assertEqual(len(r_ok["snapshot"]["models"]), 4)

    def test_get_model_catalog_payload_slot_filter(self) -> None:
        """Returns global discovered catalog and filters slot_snapshot by query."""
        initial = BridgeRequestRouter.get_model_catalog_payload(self.paths)
        self.assertTrue(initial["ok"])
        self.assertEqual(initial["discovered_catalog"]["slots"], {})
        self.assertNotIn("account_slot", initial)

        BridgeRequestRouter.record_model_catalog(
            self.paths, {"account_slot": 3, "models": self._sample_models()}
        )
        scoped = BridgeRequestRouter.get_model_catalog_payload(
            self.paths, {"chat_scope": ["/u/3/app/session_x"]}
        )
        self.assertEqual(scoped["account_slot"], 3)
        self.assertIsNotNone(scoped["slot_snapshot"])
        self.assertIsNotNone(scoped["slot_drift"])

        missing_slot = BridgeRequestRouter.get_model_catalog_payload(
            self.paths, {"account_slot": ["7"]}
        )
        self.assertEqual(missing_slot["account_slot"], 7)
        self.assertIsNone(missing_slot["slot_snapshot"])

    def test_handle_post_route_dispatch_and_miss(self) -> None:
        """Dispatches POST /model-catalog and ignores unmatched POST paths."""
        handler = _FakeRouterHandler(self.paths)
        self.assertFalse(BridgeRequestRouter.handle_post_route(handler, "/status", {}))
        self.assertEqual(handler.sent, [])

        matched = BridgeRequestRouter.handle_post_route(
            handler,
            "/model-catalog/?slot=1",
            {"accountSlot": 1, "models": self._sample_models()},
            origin="https://gemini.google.com",
        )
        self.assertTrue(matched)
        code, body, origin = handler.sent[-1]
        self.assertEqual(code, 200)
        self.assertEqual(body["account_slot"], 1)
        self.assertEqual(origin, "https://gemini.google.com")

    def test_handle_get_route_catalog_and_drift(self) -> None:
        """Serves GET /model-catalog and GET /model-catalog/drift endpoints."""
        BridgeRequestRouter.record_model_catalog(
            self.paths, {"accountSlot": 0, "models": self._sample_models()}
        )
        handler = _FakeRouterHandler(self.paths)
        self.assertFalse(BridgeRequestRouter.handle_get_route(handler, "/ping", {}))

        for route in ("/model-catalog", "/model-catalog/drift/"):
            ok = BridgeRequestRouter.handle_get_route(
                handler,
                route,
                {"account_slot": ["0"]},
                origin="https://gemini.google.com",
            )
            self.assertTrue(ok)
            code, payload, origin = handler.sent[-1]
            self.assertEqual(code, 200)
            self.assertEqual(payload["account_slot"], 0)
            self.assertIn("0", payload["discovered_catalog"]["slots"])
            self.assertEqual(origin, "https://gemini.google.com")

        router_file = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeRequestRouter.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(router_file), [])


if __name__ == "__main__":
    unittest.main()
