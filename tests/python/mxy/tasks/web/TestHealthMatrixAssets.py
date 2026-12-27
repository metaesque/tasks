"""Unit tests for mxy.tasks.web.HealthMatrixAssets."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[5]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # OoGranularityVerifier  # noqa: E402
from mxy.tasks import web  # HealthMatrixAssets  # noqa: E402


class TestHealthMatrixAssets(unittest.TestCase):
    """Verifies sanitizer-safe HTML builders, sparklines, CSS, and client JS."""

    def test_escape_and_wrapTag(self) -> None:
        """Escapes HTML entities and constructs matched opening/closing tags."""
        assets = web.HealthMatrixAssets
        el = assets.wrapTag(
            "button",
            assets.escape("Copy <Prompt> & \"Run\""),
            {"class": "btn", "disabled": False, "data-act": "copy"},
        )
        self.assertTrue(el.startswith(chr(60) + "button "))
        self.assertTrue(el.endswith(chr(60) + "/button" + chr(62)))
        self.assertTrue("&lt;Prompt&gt;" in el)
        self.assertFalse("disabled" in el)

    def test_renderSparklineSvg(self) -> None:
        """Renders colored 7-day inline SVG sparkline bars and empty fallback."""
        assets = web.HealthMatrixAssets
        empty_svg = assets.renderSparklineSvg([])
        self.assertTrue("No history" in empty_svg)
        self.assertTrue("viewBox=" in empty_svg)

        pts = [
            {"recorded_at": "2026-12-15T00:00:00Z", "status": "PASS", "tone": "green"},
            {"recorded_at": "2026-12-16T00:00:00Z", "status": "UPSTREAM_REMOVED", "tone": "amber"},
            {"recorded_at": "2026-12-17T00:00:00Z", "status": "PARSER_BROKEN", "tone": "red"},
        ]
        svg = assets.renderSparklineSvg(pts)
        for color in ("#22c55e", "#f59e0b", "#ef4444", "3-point health sparkline"):
            self.assertTrue(
                color in svg,
                f"Missing {color!r} in {len(svg)}B (head={svg[:120]!r})",
            )

    def test_renderJs_and_renderDocument(self) -> None:
        """Emits zero-CDN HTML5 document with copy and /actionz staging hooks."""
        assets = web.HealthMatrixAssets
        doc = assets.renderDocument(
            title="Health Matrix",
            body_html=assets.wrapTag("div", "ok"),
            actionz_path="/actionz",
        )
        for needle in (
            "!DOCTYPE html",
            "Health Matrix",
            "stage_repair_prompt",
            "run_health_sweep",
            "navigator.clipboard",
            "wmc-toast",
        ):
            self.assertTrue(
                needle in doc,
                f"Missing {needle!r} in {len(doc)}B (head={doc[:120]!r})",
            )
        self.assertFalse("cdn." in doc.lower())
        self.assertFalse("https://" in doc.lower())

    def test_flow_oo_granularity(self) -> None:
        """Verifies HealthMatrixAssets satisfies OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "web" / "HealthMatrixAssets.py"
        )
        verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
