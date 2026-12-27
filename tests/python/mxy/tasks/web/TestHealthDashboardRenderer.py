"""Unit tests for mxy.tasks.web.HealthDashboardRenderer."""

import sys
import unittest
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parents[5]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # OoGranularityVerifier  # noqa: E402
from mxy.tasks import web  # HealthDashboardRenderer  # noqa: E402


class TestHealthDashboardRenderer(unittest.TestCase):
    """Verifies KPI cards, project grid, canary matrix, and HTTP response."""

    @staticmethod
    def _sampleSummary() -> Dict[str, Any]:
        """Build deterministic workspace + MetaMedia health summary fixture."""
        return {
            "ok": False,
            "days": 7,
            "last_recorded_at": "2026-12-17T17:00:00Z",
            "last_commit_sha": "abc123def456",
            "kpis": {
                "project_count": 2,
                "projects_passing": 1,
                "projects_failing": 1,
                "domain_count": 3,
                "domains_healthy": 1,
                "domains_upstream_removed": 1,
                "domains_parser_broken": 1,
                "history_records": 4,
            },
            "projects": [
                {
                    "project": "tasks",
                    "status": "PASS",
                    "tone": "green",
                    "test_count": 62,
                    "duration_sec": 3.4,
                    "onset": {"first_failing_at": None, "first_failing_sha": None, "failing_streak": 0},
                    "sparkline": [{"recorded_at": "2026-12-17T17:00:00Z", "status": "PASS", "tone": "green"}],
                    "repair_prompt": "Repair todo",
                },
                {
                    "project": "media",
                    "status": "FAIL",
                    "tone": "red",
                    "test_count": 120,
                    "duration_sec": 5.1,
                    "onset": {
                        "first_failing_at": "2026-12-16T09:00:00Z",
                        "first_failing_sha": "deadbeef1111",
                        "failing_streak": 2,
                    },
                    "sparkline": [{"recorded_at": "2026-12-17T17:00:00Z", "status": "FAIL", "tone": "red"}],
                    "repair_prompt": "Repair failing unit test suite for project metamedia",
                },
            ],
            "canaries": [
                {
                    "domain": "vimeo",
                    "extractor_class": "VimeoExtractor",
                    "verdict": "HEALTHY",
                    "tone": "green",
                    "passed": 3,
                    "total": 3,
                    "onset": {"first_failing_at": None, "first_failing_sha": None, "failing_streak": 0},
                    "sparkline": [{"recorded_at": "2026-12-17T17:00:00Z", "status": "HEALTHY", "tone": "green"}],
                    "repair_prompt": "Repair vimeo",
                },
                {
                    "domain": "dailymotion",
                    "extractor_class": "DailymotionExtractor",
                    "verdict": "UPSTREAM_REMOVED",
                    "tone": "amber",
                    "passed": 2,
                    "total": 3,
                    "onset": {
                        "first_failing_at": "2026-12-16T12:00:00Z",
                        "first_failing_sha": "cafe00002222",
                        "failing_streak": 1,
                    },
                    "sparkline": [{"recorded_at": "2026-12-17T17:00:00Z", "status": "UPSTREAM_REMOVED", "tone": "amber"}],
                    "repair_prompt": "Refresh dailymotion canary URL",
                },
                {
                    "domain": "bunkr",
                    "extractor_class": "BunkrExtractor",
                    "verdict": "PARSER_BROKEN",
                    "tone": "red",
                    "passed": 1,
                    "total": 3,
                    "onset": {
                        "first_failing_at": "2026-12-15T18:00:00Z",
                        "first_failing_sha": "face33334444",
                        "failing_streak": 3,
                    },
                    "sparkline": [{"recorded_at": "2026-12-17T17:00:00Z", "status": "PARSER_BROKEN", "tone": "red"}],
                    "repair_prompt": "Diagnose BunkrExtractor",
                },
            ],
        }

    def test_renderHtml(self) -> None:
        """Renders KPI cards, project tiles, canary verdicts, onsets, & buttons."""
        html_doc = web.HealthDashboardRenderer.renderHtml(self._sampleSummary())
        for needle in (
            "MetaClaw Workspace Health Matrix",
            "1/2 PASS",
            "deadbeef1111",
            "VimeoExtractor",
            "UPSTREAM_REMOVED",
            "PARSER_BROKEN",
            "cafe00002222",
            "face33334444",
            "Copy Repair",
            "Stage",
            "Run Health Sweep",
        ):
            self.assertTrue(
                needle in html_doc,
                f"Missing {needle!r} in {len(html_doc)}B (head={html_doc[:120]!r})",
            )

    def test_buildHtmlResponse(self) -> None:
        """Returns HTTP 200 UTF-8 body on GET and empty stream on HEAD."""
        st, hdrs, chunks = web.HealthDashboardRenderer.buildHtmlResponse(
            self._sampleSummary(),
            head_only=False,
            cors_headers={"Access-Control-Allow-Origin": "*"},
        )
        body = b"".join(chunks)
        self.assertEqual(st, 200)
        self.assertEqual(int(hdrs["Content-Length"]), len(body))
        self.assertEqual(hdrs["Access-Control-Allow-Origin"], "*")
        self.assertTrue(b"MetaClaw Workspace Health Matrix" in body)

        st_h, hdrs_h, chunks_h = web.HealthDashboardRenderer.buildHtmlResponse(
            self._sampleSummary(), head_only=True
        )
        self.assertEqual(st_h, 200)
        self.assertEqual(b"".join(chunks_h), b"")
        self.assertEqual(int(hdrs_h["Content-Length"]), len(body))

    def test_flow_oo_granularity(self) -> None:
        """Verifies HealthDashboardRenderer satisfies OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "web"
            / "HealthDashboardRenderer.py"
        )
        verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
