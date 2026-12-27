"""Offline unit tests for mxy.tasks.BridgePromptsCatalogRoute."""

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

from mxy.tasks.BridgePromptsCatalogRoute import BridgePromptsCatalogRoute  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeBridgeHandler:
    """Minimal HTTP handler stub capturing _send_json calls."""

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.sent: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(
        self, status: int, payload: Dict[str, Any], origin: str = ""
    ) -> None:
        self.sent.append((status, payload, origin))


class TestBridgePromptsCatalogRoute(unittest.TestCase):
    """Verifies GET /prompts-catalog metadata, filters, body inclusion, and dispatch."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        prompts_dir = self.root / "config" / "prompts"
        prompts_dir.mkdir(parents=True, exist_ok=True)
        (prompts_dir / "sprint_project_arch_sweep.md").write_text(
            "[HIGH]\n\n# Project Architecture Sweep\n\nAudit module boundaries.\n",
            encoding="utf-8",
        )
        (prompts_dir / "alpha_triage.md").write_text(
            "Quick triage checklist for incidents.\n",
            encoding="utf-8",
        )
        (prompts_dir / "ignore_me.txt").write_text("Not markdown.\n", encoding="utf-8")
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extractTemplateMeta(self) -> None:
        """Extracts heading title, first prose summary, and relative path."""
        target = self.paths.prompts_dir / "sprint_project_arch_sweep.md"
        meta = BridgePromptsCatalogRoute.extractTemplateMeta(
            self.paths, target, include_body=False
        )
        self.assertEqual(meta["slug"], "sprint_project_arch_sweep")
        self.assertEqual(meta["title"], "Project Architecture Sweep")
        self.assertEqual(meta["rel_path"], "config/prompts/sprint_project_arch_sweep.md")
        self.assertEqual(meta["summary"], "Audit module boundaries.")
        self.assertFalse("body" in meta)

    def test_buildCatalogPayload_sorted(self) -> None:
        """Returns sorted markdown templates only and omits non-markdown files."""
        payload = BridgePromptsCatalogRoute.buildCatalogPayload(self.paths)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 2)
        self.assertEqual(
            [t["slug"] for t in payload["templates"]],
            ["alpha_triage", "sprint_project_arch_sweep"],
        )

    def test_buildCatalogPayload_filters(self) -> None:
        """Filters catalog entries by prefix and case-insensitive q substring."""
        by_prefix = BridgePromptsCatalogRoute.buildCatalogPayload(
            self.paths, {"prefix": ["sprint_"]}
        )
        self.assertEqual([t["slug"] for t in by_prefix["templates"]], ["sprint_project_arch_sweep"])

        by_query = BridgePromptsCatalogRoute.buildCatalogPayload(
            self.paths, {"q": ["INCIDENTS"]}
        )
        self.assertEqual([t["slug"] for t in by_query["templates"]], ["alpha_triage"])

    def test_buildCatalogPayload_body(self) -> None:
        """Includes template body when include_body=1 or exact slug is requested."""
        with_flag = BridgePromptsCatalogRoute.buildCatalogPayload(
            self.paths, {"include_body": ["1"]}
        )
        self.assertTrue("body" in with_flag["templates"][0])

        by_slug = BridgePromptsCatalogRoute.buildCatalogPayload(
            self.paths, {"slug": ["sprint_project_arch_sweep"]}
        )
        self.assertEqual(by_slug["count"], 1)
        body = by_slug["templates"][0]["body"]
        self.assertTrue("Audit module boundaries." in body, f"Missing text in {len(body)}B")

    def test_handleGetRoute(self) -> None:
        """Dispatches GET /prompts-catalog and returns False for unmatched paths."""
        handler = _FakeBridgeHandler(self.paths)
        self.assertFalse(BridgePromptsCatalogRoute.handleGetRoute(handler, "/ping", {}))
        self.assertEqual(handler.sent, [])

        matched = BridgePromptsCatalogRoute.handleGetRoute(
            handler,
            "/prompts-catalog/",
            {"prefix": ["sprint_"]},
            origin="https://gemini.google.com",
        )
        self.assertTrue(matched)
        status, payload, origin = handler.sent[-1]
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(origin, "https://gemini.google.com")

    def test_flow_ooGranularityBounds(self) -> None:
        """Verifies BridgePromptsCatalogRoute passes OoGranularityVerifier."""
        rel = "tasks/lib/python/mxy/tasks/BridgePromptsCatalogRoute.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
